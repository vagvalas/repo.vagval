import http.client
import io
import socket
import ssl
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from vagval.core import download as download_module
from vagval.core.download import DownloadError, fetch_bytes, make_opener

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


# ---- fetch_bytes ------------------------------------------------------------------------------------


def test_fetch_bytes(tmp_path):
    op = FakeOpener(b'{"schema": 1}')
    assert fetch_bytes("https://vagval.com/repo.vagval/presets/presets.json", op) == b'{"schema": 1}'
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


def test_fetch_bytes_network_error_keeps_cause_and_detail():
    refused = urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))

    def opener(url, headers):
        raise refused

    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", opener)
    assert info.value.__cause__ is refused and info.value.detail.startswith("URLError: ")
    assert "Connection refused" in info.value.detail


def test_fetch_bytes_certificate_failure_says_so():
    cert = urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))

    def opener(url, headers):
        raise cert

    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", opener)
    assert info.value.reason == "network" and info.value.__cause__ is cert
    assert "certificate verify failed" in info.value.detail


def test_fetch_bytes_read_error_mid_body_keeps_cause_and_detail():
    reset = ConnectionResetError("reset by peer")
    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", FakeOpener(b"z" * 500, drop_after=100, drop_error=reset))
    assert info.value.__cause__ is reset and info.value.detail == "ConnectionResetError: reset by peer"


def test_fetch_bytes_cut_short_body_keeps_cause_and_detail():
    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", FakeOpener(b"z" * 500, drop_after=100, drop_error=SILENT))
    assert isinstance(info.value.__cause__, ConnectionError) and "Content-Length" in info.value.detail


def test_fetch_bytes_network_error_mid_body():
    op = FakeOpener(b"z" * 500, drop_after=100)
    with pytest.raises(DownloadError) as info:
        fetch_bytes("https://x/y", op)
    assert info.value.reason == "network" and op.responses[0].closed


@pytest.mark.parametrize("url", ["http://vagval.com/presets.json", "file:///etc/passwd", "ftp://x/y", "vagval.com/x"])
def test_fetch_bytes_rejects_a_url_that_is_not_https_before_any_request(url):
    op = FakeOpener(b"{}")
    with pytest.raises(DownloadError) as info:
        fetch_bytes(url, op)
    assert info.value.reason == "insecure_url" and op.requests == []


# ---- DownloadError ---------------------------------------------------------------


def test_download_error_carries_its_reason():
    err = DownloadError("http_404")
    assert err.reason == "http_404" and str(err) == "http_404" and isinstance(err, Exception)
    assert err.detail == ""


def test_download_error_can_carry_a_detail():
    err = DownloadError("network", "URLError: <urlopen error timed out>")
    assert err.reason == "network" and str(err) == "network" and err.detail == "URLError: <urlopen error timed out>"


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
