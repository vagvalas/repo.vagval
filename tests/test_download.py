import hashlib
import http.client
import io
import socket
import ssl
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import vagval
from vagval.core import download as download_module
from vagval.core import package
from vagval.core.download import DownloadError, download, fetch_bytes, make_opener

URL = "https://github.com/vagvalas/repo.vagval/releases/download/build-x-1.0.0/x-1.0.0.zip"
DATA = bytes(range(256)) * 20  # 5120 bytes
SHA = hashlib.sha256(DATA).hexdigest()


# ---- fakes -----------------------------------------------------------------------------------------


SILENT = object()


class FakeResponse:
    """A response over body. Once drop_at bytes have been served, read() raises drop_error; or, with
    drop_error=SILENT, it just returns b"" like http.client does when the connection dies mid-body."""

    def __init__(self, status=200, body=b"", headers=None, drop_at=None, drop_error=None):
        self.status = status
        self.headers = headers or {}
        self._body = body
        self._pos = 0
        self._drop_at = drop_at
        self._drop_error = drop_error or ConnectionResetError("connection dropped")
        self.closed = False

    def read(self, n=-1):
        if self._drop_at is not None and self._pos >= self._drop_at and self._pos < len(self._body):
            if self._drop_error is SILENT:
                return b""
            raise self._drop_error
        end = len(self._body) if n is None or n < 0 else self._pos + n
        if self._drop_at is not None:
            end = min(end, self._drop_at)
        data = self._body[self._pos : end]
        self._pos += len(data)
        return data

    def close(self):
        self.closed = True


class EndlessResponse:
    """Streams b"x" forever and counts what was asked for, like a hostile server."""

    status = 200
    headers = {}

    def __init__(self):
        self.served = 0
        self.closed = False

    def read(self, n=-1):
        assert n is not None and n > 0, "an unbounded read from an endless stream"
        self.served += n
        return b"x" * n

    def close(self):
        self.closed = True


class FakeOpener:
    """Serves data. The first `drops` requests drop the connection after drop_after bytes.

    ranges: honour "Range: bytes=N-" with a 206. fail_open: the first N calls raise before any response.
    Every request's headers are recorded in .requests.
    """

    def __init__(
        self, data=b"", status=200, drop_after=None, drops=1, ranges=False, fail_open=0, drop_error=None,
        open_error=None, no_length=False,
    ):  # fmt: skip
        self.data = data
        self.status = status
        self.drop_after = drop_after
        self.drops = drops
        self.ranges = ranges
        self.fail_open = fail_open
        self.drop_error = drop_error
        self.open_error = open_error or ConnectionRefusedError("refused")
        self.no_length = no_length
        self.requests = []
        self.responses = []

    def __call__(self, url, headers):
        index = len(self.requests)
        self.requests.append(dict(headers))
        if index < self.fail_open:
            raise self.open_error
        if self.status != 200:
            response = FakeResponse(self.status, b"")
        else:
            body, status, response_headers = self.data, 200, {}
            wanted = headers.get("Range")
            if self.ranges and wanted:
                start = int(wanted[len("bytes=") : -1])
                body, status = self.data[start:], 206
                response_headers = {"Content-Range": "bytes %d-%d/%d" % (start, len(self.data) - 1, len(self.data))}
            if not self.no_length:
                response_headers["Content-Length"] = str(len(body))  # what this response's body should come to
            drop_at = self.drop_after if index < self.drops else None
            response = FakeResponse(status, body, response_headers, drop_at, self.drop_error)
        self.responses.append(response)
        return response


def noop(done, total):
    pass


def never():
    return False


def run(tmp_path, opener=None, **overrides):
    """download() into tmp_path/z with the usual good arguments; returns the destination path."""
    dest = str(tmp_path / "z")
    args = dict(
        url=URL, dest=dest, size=len(DATA), sha256=SHA, opener=opener or FakeOpener(DATA),
        progress=noop, cancelled=never,
    )  # fmt: skip
    args.update(overrides)
    download(**args)
    return dest


def reason_of(tmp_path, opener=None, **overrides):
    """The DownloadError.reason download() raises; fails the test when it raises nothing."""
    with pytest.raises(DownloadError) as info:
        run(tmp_path, opener, **overrides)
    return info.value.reason


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


# ---- download: the good path and resuming ----------------------------------------------------------


def test_ok(tmp_path):
    dest = run(tmp_path)
    assert read(dest) == DATA


def test_progress_reports_bytes_so_far(tmp_path):
    seen = []
    run(tmp_path, chunk=1000, progress=lambda done, total: seen.append((done, total)))
    assert seen == [(1000, len(DATA)), (2000, len(DATA)), (3000, len(DATA)), (4000, len(DATA)), (5000, len(DATA)),
                    (len(DATA), len(DATA))]  # fmt: skip


def test_stale_dest_is_replaced_not_appended_to(tmp_path):
    (tmp_path / "z").write_bytes(b"left over from an older run")
    dest = run(tmp_path)
    assert read(dest) == DATA


def test_resume_after_drop(tmp_path):
    op = FakeOpener(DATA, drop_after=1000, ranges=True)
    dest = run(tmp_path, op)
    assert len(op.requests) == 2
    assert "Range" not in op.requests[0] and op.requests[1]["Range"] == "bytes=1000-"
    assert read(dest) == DATA


def test_resume_survives_several_drops(tmp_path):
    op = FakeOpener(DATA, drop_after=1000, drops=2, ranges=True)
    dest = run(tmp_path, op)
    assert [r.get("Range") for r in op.requests] == [None, "bytes=1000-", "bytes=2000-"]
    assert read(dest) == DATA


def test_server_that_ignores_range_restarts_from_zero(tmp_path):
    op = FakeOpener(DATA, drop_after=1000, ranges=False)
    dest = run(tmp_path, op)
    assert op.requests[1]["Range"] == "bytes=1000-"  # asked for the rest, got a 200 with everything
    assert read(dest) == DATA  # not 1000 bytes plus the whole file


@pytest.mark.parametrize(
    "error",
    [
        ConnectionResetError("reset"),
        socket.timeout("timed out"),
        http.client.IncompleteRead(b"abc"),
        ssl.SSLError("bad record mac"),
    ],
)
def test_any_network_error_mid_stream_is_retried(tmp_path, error):
    op = FakeOpener(DATA, drop_after=1000, ranges=True, drop_error=error)
    assert read(run(tmp_path, op)) == DATA


def test_a_body_cut_short_without_an_error_is_resumed(tmp_path):
    # http.client hands back a clean end of data when the connection dies before Content-Length is reached
    op = FakeOpener(DATA, drop_after=1000, ranges=True, drop_error=SILENT)
    dest = run(tmp_path, op)
    assert op.requests[1]["Range"] == "bytes=1000-" and read(dest) == DATA


def test_a_cut_short_body_that_never_completes_gives_network(tmp_path):
    op = FakeOpener(DATA, drop_after=1000, drops=99, ranges=True, drop_error=SILENT)
    assert reason_of(tmp_path, op) == "network"
    assert len(op.requests) == 3 and not (tmp_path / "z").exists()


def test_a_failure_of_the_closing_read_after_all_bytes_arrived_is_not_fatal(tmp_path):
    class DiesAtTheEnd(FakeResponse):
        def read(self, n=-1):
            data = super().read(n)
            if not data:
                raise ssl.SSLEOFError(8, "EOF occurred in violation of protocol")
            return data

    requests = []

    def opener(url, headers):
        requests.append(headers)
        return DiesAtTheEnd(200, DATA)

    dest = run(tmp_path, opener)
    assert len(requests) == 1 and read(dest) == DATA  # no pointless "Range: bytes=<size>-" request


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError("refused"),
        urllib.error.URLError(socket.gaierror("no such host")),
        http.client.BadStatusLine("garbage"),
        http.client.RemoteDisconnected("closed without a response"),
    ],
)
def test_failure_to_connect_is_retried(tmp_path, error):
    op = FakeOpener(DATA, fail_open=2, open_error=error)
    dest = run(tmp_path, op)
    assert len(op.requests) == 3 and read(dest) == DATA


def test_gives_up_after_retries(tmp_path):
    op = FakeOpener(DATA, drop_after=0, drops=99)
    assert reason_of(tmp_path, op) == "network"
    assert len(op.requests) == 3  # the default retries
    assert not (tmp_path / "z").exists()


def test_retries_is_the_number_of_failed_requests_allowed(tmp_path):
    op = FakeOpener(DATA, fail_open=99)
    assert reason_of(tmp_path, op, retries=5) == "network"
    assert len(op.requests) == 5


def test_connection_errors_to_the_end_give_network_and_leave_nothing(tmp_path):
    assert reason_of(tmp_path, FakeOpener(DATA, fail_open=99)) == "network"
    assert not (tmp_path / "z").exists()


def test_every_response_is_closed(tmp_path):
    op = FakeOpener(DATA, drop_after=1000, ranges=True)
    run(tmp_path, op)
    assert op.responses and all(r.closed for r in op.responses)


# ---- download: verification ------------------------------------------------------------------------


def test_checksum_mismatch_deletes(tmp_path):
    assert reason_of(tmp_path, sha256="0" * 64) == "checksum_mismatch"
    assert not (tmp_path / "z").exists()


def test_checksum_is_compared_ignoring_case(tmp_path):
    assert read(run(tmp_path, sha256=SHA.upper())) == DATA


def test_size_mismatch_when_the_server_sends_less(tmp_path):
    assert reason_of(tmp_path, size=len(DATA) + 1) == "size_mismatch"
    assert not (tmp_path / "z").exists()


def test_size_mismatch_when_the_server_sends_less_and_announced_no_length(tmp_path):
    assert reason_of(tmp_path, FakeOpener(DATA, no_length=True), size=len(DATA) + 1) == "size_mismatch"


def test_size_mismatch_when_the_server_sends_more(tmp_path):
    assert reason_of(tmp_path, FakeOpener(DATA + b"extra"), chunk=100) == "size_mismatch"
    assert not (tmp_path / "z").exists()


def test_an_endless_stream_is_cut_off_just_past_size(tmp_path):
    endless = EndlessResponse()
    assert reason_of(tmp_path, lambda url, headers: endless) == "size_mismatch"
    assert endless.served <= len(DATA) + 1
    assert endless.closed and not (tmp_path / "z").exists()


def test_http_error_is_not_retried(tmp_path):
    op = FakeOpener(status=404)
    assert reason_of(tmp_path, op) == "http_404"
    assert len(op.requests) == 1 and not (tmp_path / "z").exists()


def test_a_partial_answer_to_a_request_without_range_is_an_error(tmp_path):
    assert reason_of(tmp_path, lambda url, headers: FakeResponse(206, DATA[1000:])) == "http_206"
    assert not (tmp_path / "z").exists()


def test_http_error_during_a_resume_is_reported(tmp_path):
    def opener(url, headers):
        if "Range" in headers:
            return FakeResponse(416)
        return FakeResponse(200, DATA, drop_at=1000)

    assert reason_of(tmp_path, opener) == "http_416"
    assert not (tmp_path / "z").exists()


# ---- download: cancelling and cleaning up ----------------------------------------------------------


def test_cancel_deletes(tmp_path):
    op = FakeOpener(DATA)
    assert reason_of(tmp_path, op, cancelled=lambda: True) == "cancelled"
    assert op.requests == [] and not (tmp_path / "z").exists()


def test_cancel_in_the_middle_deletes_the_partial_file(tmp_path):
    state = {"calls": 0}

    def cancelled():
        state["calls"] += 1
        return state["calls"] > 3

    op = FakeOpener(DATA)
    assert reason_of(tmp_path, op, cancelled=cancelled, chunk=1000) == "cancelled"
    assert not (tmp_path / "z").exists() and all(r.closed for r in op.responses)


def test_any_error_deletes_the_file_even_a_foreign_one(tmp_path):
    def progress(done, total):
        raise RuntimeError("the UI died")

    with pytest.raises(RuntimeError):
        run(tmp_path, progress=progress)
    assert not (tmp_path / "z").exists()


def test_a_failed_download_also_removes_an_older_file_at_dest(tmp_path):
    (tmp_path / "z").write_bytes(b"left over")
    assert reason_of(tmp_path, sha256="0" * 64) == "checksum_mismatch"
    assert not (tmp_path / "z").exists()


def test_a_disk_error_is_not_mistaken_for_a_network_error(tmp_path):
    dest = str(tmp_path / "no" / "such" / "folder" / "z")
    op = FakeOpener(DATA)
    with pytest.raises(OSError):
        download(URL, dest, len(DATA), SHA, op, noop, never)
    assert op.requests == []


# ---- the request ------------------------------------------------------------------------------------


def test_user_agent(tmp_path):
    op = FakeOpener(DATA)
    run(tmp_path, op)
    assert op.requests[0]["User-Agent"] == "VAGVAL-Wizard/2.0.0" == vagval.USER_AGENT


def test_user_agent_on_a_resumed_request_too(tmp_path):
    op = FakeOpener(DATA, drop_after=1000, ranges=True)
    run(tmp_path, op)
    assert [r["User-Agent"] for r in op.requests] == ["VAGVAL-Wizard/2.0.0"] * 2


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/x.zip",
        "ftp://github.com/x.zip",
        "file:///etc/passwd",
        "//github.com/x.zip",
        "github.com/x.zip",
        "https://[not-an-address/x.zip",
        "",
    ],
)
def test_download_rejects_a_url_that_is_not_https_before_any_request(tmp_path, url):
    op = FakeOpener(DATA)
    assert reason_of(tmp_path, op, url=url) == "insecure_url"
    assert op.requests == [] and not (tmp_path / "z").exists()


def test_https_scheme_is_matched_ignoring_case(tmp_path):
    assert read(run(tmp_path, url="HTTPS://github.com/x.zip")) == DATA


# ---- fetch_bytes ------------------------------------------------------------------------------------


def test_fetch_bytes(tmp_path):
    op = FakeOpener(b'{"schema": 1}')
    assert fetch_bytes("https://vagval.com/repo.vagval/builds/builds.json", op) == b'{"schema": 1}'
    assert op.requests == [{"User-Agent": "VAGVAL-Wizard/2.0.0"}] and op.responses[0].closed


def test_fetch_bytes_reads_all_of_a_multi_chunk_body():
    body = b"y" * 200_000
    assert fetch_bytes("https://x/y", FakeOpener(body)) == body


def test_fetch_bytes_limit_is_enforced():
    body = b"y" * 1001
    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", FakeOpener(body), limit=1000)
    assert info.value.reason == "size_mismatch"
    assert fetch_bytes("https://x/y", FakeOpener(body[:1000]), limit=1000) == body[:1000]


def test_fetch_bytes_stops_reading_an_endless_stream():
    endless = EndlessResponse()
    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", lambda url, headers: endless, limit=1000)
    assert info.value.reason == "size_mismatch"
    assert endless.served <= 1001 and endless.closed


def test_fetch_bytes_http_error():
    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", FakeOpener(status=503))
    assert info.value.reason == "http_503"


@pytest.mark.parametrize(
    "error", [ConnectionRefusedError("no"), socket.timeout("slow"), http.client.IncompleteRead(b"")]
)
def test_fetch_bytes_network_error(error):
    def opener(url, headers):
        raise error

    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", opener)
    assert info.value.reason == "network"


def test_fetch_bytes_body_cut_short_without_an_error():
    op = FakeOpener(b"z" * 500, drop_after=100, drop_error=SILENT)
    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", op)
    assert info.value.reason == "network"


def test_fetch_bytes_without_a_length_takes_what_comes():
    assert fetch_bytes("https://x/y", FakeOpener(b"z" * 500, no_length=True)) == b"z" * 500


def test_fetch_bytes_network_error_mid_body():
    op = FakeOpener(b"z" * 500, drop_after=100)
    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", op)
    assert info.value.reason == "network" and op.responses[0].closed


@pytest.mark.parametrize("url", ["http://vagval.com/builds.json", "file:///etc/passwd", "ftp://x/y", "vagval.com/x"])
def test_fetch_bytes_rejects_a_url_that_is_not_https_before_any_request(url):
    op = FakeOpener(b"{}")
    with pytest.raises(DownloadError) as info:
        fetch_bytes(url, op)
    assert info.value.reason == "insecure_url" and op.requests == []


# ---- DownloadError and the re-export ---------------------------------------------------------------


def test_download_error_carries_its_reason():
    err = DownloadError("http_404")
    assert err.reason == "http_404" and str(err) == "http_404" and isinstance(err, Exception)


def test_sha256_file_is_the_packagers():
    assert download_module.sha256_file is package.sha256_file


# ---- make_opener: TLS verified, certifi as the only fallback ---------------------------------------


class _Handler:
    """Stands in for urllib's HTTPSHandler: remembers the context it was built with."""

    def __init__(self, context=None):
        self.context = context


class _Director:
    """Stands in for the OpenerDirector build_opener returns."""

    def __init__(self, handlers, script):
        self.handlers = handlers
        self._script = script

    def open(self, request, timeout=None):
        context = next(h.context for h in self.handlers if isinstance(h, _Handler))
        self._script.append((request.full_url, dict(request.header_items()), timeout, context))
        outcome = self._script.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _Script(list):
    def __init__(self, outcomes):
        super().__init__()
        self.outcomes = list(outcomes)


def patch_urllib(monkeypatch, outcomes):
    """Replace the SSL context, HTTPS handler and opener director; returns (cafiles seen, requests made).

    outcomes: what each opener.open() call does in turn (an exception to raise, or a value to return).
    """
    cafiles = []
    script = _Script(outcomes)

    def create_default_context(purpose=ssl.Purpose.SERVER_AUTH, *, cafile=None, capath=None, cadata=None):
        cafiles.append(cafile)
        return ("context", cafile)

    monkeypatch.setattr(ssl, "create_default_context", create_default_context)
    monkeypatch.setattr(urllib.request, "HTTPSHandler", _Handler)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: _Director(handlers, script))
    return cafiles, script


def cert_error():
    reason = ssl.SSLCertVerificationError(1, "certificate verify failed: unable to get local issuer certificate")
    return urllib.error.URLError(reason)


def test_tls_fallback_uses_cafile(monkeypatch):
    cafiles, script = patch_urllib(monkeypatch, [cert_error(), "response"])
    result = make_opener("/ca.pem")("https://x", {"User-Agent": "UA"})
    assert result == "response"
    assert cafiles == [None, "/ca.pem"]
    assert [call[3] for call in script] == [("context", None), ("context", "/ca.pem")]  # each try used its own context
    assert script[1][1] == {"User-agent": "UA"} and script[1][2] > 0  # headers sent again, with a timeout


def test_tls_fallback_also_catches_a_bare_cert_error(monkeypatch):
    bare = ssl.SSLCertVerificationError(1, "certificate verify failed")
    cafiles, _ = patch_urllib(monkeypatch, [bare, "response"])
    assert make_opener("/ca.pem")("https://x", {}) == "response"
    assert cafiles == [None, "/ca.pem"]


def test_tls_fallback_happens_only_once(monkeypatch):
    cafiles, script = patch_urllib(monkeypatch, [cert_error(), cert_error(), "never reached"])
    with pytest.raises(urllib.error.URLError):
        make_opener("/ca.pem")("https://x", {})
    assert cafiles == [None, "/ca.pem"] and len(script) == 2


def test_no_fallback_without_a_cafile(monkeypatch):
    cafiles, script = patch_urllib(monkeypatch, [cert_error(), "never reached"])
    with pytest.raises(urllib.error.URLError):
        make_opener(None)("https://x", {})
    assert cafiles == [None] and len(script) == 1


def test_no_fallback_for_other_errors(monkeypatch):
    cafiles, script = patch_urllib(monkeypatch, [urllib.error.URLError(ConnectionRefusedError("no")), "never reached"])
    with pytest.raises(urllib.error.URLError):
        make_opener("/ca.pem")("https://x", {})
    assert cafiles == [None] and len(script) == 1


def test_a_good_certificate_never_touches_the_cafile(monkeypatch):
    cafiles, _ = patch_urllib(monkeypatch, ["response"])
    assert make_opener("/ca.pem")("https://x", {}) == "response"
    assert cafiles == [None]


def test_http_error_becomes_a_response_with_a_status(monkeypatch):
    err = urllib.error.HTTPError("https://x", 404, "Not Found", {"X-Test": "1"}, io.BytesIO(b""))
    patch_urllib(monkeypatch, [err])
    response = make_opener(None)("https://x", {})
    assert response.status == 404 and response.headers.get("X-Test") == "1"
    response.close()


def test_the_opener_refuses_a_url_that_is_not_https(monkeypatch):
    _, script = patch_urllib(monkeypatch, ["never reached"])
    with pytest.raises(DownloadError) as info:
        make_opener("/ca.pem")("file:///etc/passwd", {})
    assert info.value.reason == "insecure_url" and len(script) == 0


def test_the_opener_is_built_with_the_https_only_redirect_handler(monkeypatch):
    seen = []
    patch_urllib(monkeypatch, ["response"])
    monkeypatch.setattr(
        urllib.request, "build_opener", lambda *handlers: seen.extend(handlers) or _Director(handlers, _Script(["r"]))
    )
    make_opener(None)("https://x", {})
    assert any(isinstance(h, download_module._HttpsOnlyRedirect) for h in seen)


def test_redirects_may_not_leave_https():
    handler = download_module._HttpsOnlyRedirect()
    request = urllib.request.Request("https://github.com/a.zip", headers={"Range": "bytes=5-"})
    with pytest.raises(DownloadError) as info:
        handler.redirect_request(request, None, 302, "Found", {}, "http://objects.example.com/a.zip")
    assert info.value.reason == "insecure_url"
    followed = handler.redirect_request(request, None, 302, "Found", {}, "https://objects.example.com/a.zip")
    assert followed.full_url == "https://objects.example.com/a.zip" and followed.get_header("Range") == "bytes=5-"


def test_never_unverified():
    source = Path(download_module.__file__).read_text(encoding="utf-8")
    for forbidden in ("_create_unverified_context", "CERT_NONE", "check_hostname", "_create_default_https_context"):
        assert forbidden not in source
