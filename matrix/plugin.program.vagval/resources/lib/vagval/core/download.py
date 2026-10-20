"""Downloads for the wizard: build zips (checked, resumable) and small JSON files (catalog, keepmap).

Everything goes over https with the certificate chain and host name verified; the only fallback is a retry with
the certifi CA bundle, never a switch to unverified TLS. A download either ends with a complete file of the
expected size and sha256 at the destination, or with an exception and nothing at the destination: the install
flow relies on that to be able to say "nothing changed". Pure Python (urllib), no Kodi imports.

Network access goes through an opener, a function (url, headers) -> response; tests pass a fake one, the wizard
passes make_opener(...). A response has .status, .headers (.get), .read(n) and .close().
"""

import http.client
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional

from vagval import USER_AGENT

from .package import sha256_file

__all__ = ["DownloadError", "Opener", "download", "fetch_bytes", "make_opener", "sha256_file"]

Opener = Callable[[str, Dict[str, str]], Any]

_TIMEOUT = 30.0  # seconds without a byte before a request counts as failed
_CHUNK = 65536
# What a dropped, refused, timed-out or cut-short connection raises (IncompleteRead is not an OSError).
_NETWORK_ERRORS = (OSError, http.client.HTTPException)


class DownloadError(Exception):
    """A download failed. reason is "cancelled", "network", "size_mismatch", "checksum_mismatch", "insecure_url"
    or "http_<status>"."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _require_https(url: str) -> None:
    try:
        scheme = urllib.parse.urlsplit(url).scheme.lower()
    except ValueError:  # e.g. "https://[not-an-address"
        scheme = ""
    if scheme != "https":
        raise DownloadError("insecure_url")


# ---- the real opener --------------------------------------------------------------------------------


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follows redirects (GitHub releases redirect to a CDN) but never to anything that is not https."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _require_https(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _ErrorResponse:
    """An HTTPError seen as a response, so a 404 reaches download() as a status and not as an exception."""

    def __init__(self, error: urllib.error.HTTPError):
        self._error = error
        self.status = error.code
        self.headers = error.headers

    def read(self, n: int = -1) -> bytes:
        return self._error.read(n)

    def close(self) -> None:
        self._error.close()


def _is_cert_error(exc: BaseException) -> bool:
    if isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError):
        exc = exc.reason  # urllib wraps the TLS error of a failed handshake
    return isinstance(exc, ssl.SSLCertVerificationError)


def _open(context: ssl.SSLContext, url: str, headers: Dict[str, str], timeout: float) -> Any:
    director = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), _HttpsOnlyRedirect())
    try:
        return director.open(urllib.request.Request(url, headers=headers), timeout=timeout)
    except urllib.error.HTTPError as err:
        return _ErrorResponse(err)


def make_opener(cafile: Optional[str] = None, timeout: float = _TIMEOUT) -> Opener:
    """An opener over urllib. TLS is verified with the system store; if that fails on the certificate and cafile
    (the certifi bundle) is given, the same request is tried once more verified against cafile only."""

    def opener(url: str, headers: Dict[str, str]) -> Any:
        _require_https(url)
        try:
            return _open(ssl.create_default_context(), url, headers, timeout)
        except (urllib.error.URLError, ssl.SSLCertVerificationError) as exc:
            if not cafile or not _is_cert_error(exc):
                raise
        return _open(ssl.create_default_context(cafile=cafile), url, headers, timeout)

    return opener


# ---- downloading ------------------------------------------------------------------------------------


class _Dropped(Exception):
    """The connection failed while a response was being read (internal; counts as one failed request)."""


def _cut_short(response: Any, received: int) -> bool:
    """True when the body ended before the Content-Length the server announced.

    http.client reports a connection that dies mid-body as a clean end of data, not as an error, so a plain
    read() that returns nothing is not proof the server was done.
    """
    try:
        return received < int(response.headers.get("Content-Length"))
    except (TypeError, ValueError, AttributeError):
        return False  # no (usable) length announced: nothing to compare with


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass  # already gone, or not ours to remove; never mask the error being handled


def _receive(
    response: Any,
    dest: str,
    size: int,
    have: int,
    progress: Callable[[int, int], None],
    cancelled: Callable[[], bool],
    chunk: int,
) -> int:
    """Write one response into dest and return the number of bytes dest then holds.

    have is what dest holds before this response. Raises _Dropped when the connection fails mid-stream and
    DownloadError for an HTTP status, a cancel or a body that is not size bytes long. Reads never go past
    size + 1 bytes in total, so a server that does not stop cannot keep us reading.
    """
    status = response.status
    if status == 206 and have:
        mode = "ab"  # the rest of the file, as asked
    elif status == 200:
        mode, have = "wb", 0  # all of it: the server ignored the Range header, so start over
    else:
        raise DownloadError("http_%d" % status)
    received = 0
    with open(dest, mode) as fh:
        while True:
            if cancelled():
                raise DownloadError("cancelled")
            try:
                data = response.read(min(chunk, size - have + 1))
            except _NETWORK_ERRORS as exc:
                raise _Dropped() from exc
            if not data:
                if _cut_short(response, received):
                    raise _Dropped()
                return have
            have += len(data)
            received += len(data)
            if have > size:
                raise DownloadError("size_mismatch")
            fh.write(data)
            progress(have, size)


def _download(
    url: str,
    dest: str,
    size: int,
    sha256: str,
    opener: Opener,
    progress: Callable[[int, int], None],
    cancelled: Callable[[], bool],
    retries: int,
    chunk: int,
) -> None:
    _require_https(url)
    open(dest, "wb").close()  # start from an empty file, whatever was at dest before
    have = 0
    failures = 0
    while True:
        if cancelled():
            raise DownloadError("cancelled")
        headers = {"User-Agent": USER_AGENT}
        if have:
            headers["Range"] = "bytes=%d-" % have
        try:
            response = opener(url, headers)
        except _NETWORK_ERRORS:
            response = None
        if response is not None:
            try:
                have = _receive(response, dest, size, have, progress, cancelled, chunk)
                break
            except _Dropped:
                have = os.path.getsize(dest)  # keep what arrived and ask for the rest
                if have == size:
                    break  # all of it came; only the closing read failed. The checksum below has the last word
            finally:
                response.close()
        failures += 1
        if failures >= retries:
            raise DownloadError("network")
    if have != size:
        raise DownloadError("size_mismatch")
    if sha256_file(dest) != sha256.lower():
        raise DownloadError("checksum_mismatch")


def download(
    url: str,
    dest: str,
    size: int,
    sha256: str,
    opener: Opener,
    progress: Callable[[int, int], None],
    cancelled: Callable[[], bool],
    retries: int = 3,
    chunk: int = _CHUNK,
) -> None:
    """Download url to dest, which must end up exactly size bytes with the given sha256.

    progress(done, total) is called after each chunk; cancelled() is polled before each request and each chunk.
    A connection that fails mid-stream is resumed with a Range request (a server that answers 200 instead is
    read again from the start); after `retries` failed requests in all, this gives up. HTTP errors are not retried.
    Raises DownloadError("insecure_url") for a URL that is not https, without any request. On any error at all,
    including ones that are not DownloadErrors, dest is deleted first.
    """
    try:
        _download(url, dest, size, sha256, opener, progress, cancelled, retries, chunk)
    except BaseException:
        _remove(dest)
        raise


def fetch_bytes(url: str, opener: Opener, limit: int = 5_000_000) -> bytes:
    """GET url (https only) and return the body; one attempt, never more than limit bytes.

    Raises DownloadError: "insecure_url", "network", "http_<status>", or "size_mismatch" for a body over limit.
    """
    _require_https(url)
    try:
        response = opener(url, {"User-Agent": USER_AGENT})
    except _NETWORK_ERRORS:
        raise DownloadError("network")
    try:
        if response.status != 200:
            raise DownloadError("http_%d" % response.status)
        body = bytearray()
        while True:
            try:
                data = response.read(min(_CHUNK, limit - len(body) + 1))
            except _NETWORK_ERRORS:
                raise DownloadError("network")
            if not data:
                if _cut_short(response, len(body)):
                    raise DownloadError("network")
                return bytes(body)
            body += data
            if len(body) > limit:
                raise DownloadError("size_mismatch")
    finally:
        response.close()
