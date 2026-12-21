"""Small downloads for the wizard: JSON files (the presets catalog, the keepmap) over https.

Everything goes over https with the certificate chain and host name verified; the only fallback is a retry with
the certifi CA bundle, never a switch to unverified TLS. Pure Python (urllib), no Kodi imports.

Network access goes through an opener, a function (url, headers) -> response; tests pass a fake one, the wizard
passes make_opener(...). A response has .status, .headers (.get), .read(n) and .close().
"""

import http.client
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional

from vagval import USER_AGENT

__all__ = ["DownloadError", "Opener", "fetch_bytes", "make_opener"]

Opener = Callable[[str, Dict[str, str]], Any]

_TIMEOUT = 30.0  # seconds without a byte before a request counts as failed
_CHUNK = 65536
_DETAIL_MAX = 200
# What a dropped, refused, timed-out or cut-short connection raises (IncompleteRead is not an OSError).
_NETWORK_ERRORS = (OSError, http.client.HTTPException)


class DownloadError(Exception):
    """A download failed. reason is "network", "size_mismatch", "insecure_url" or "http_<status>". detail is a short
    human-readable cause for logs ("URLError: <urlopen error ...>"), empty when the reason says it all. For "network" the exception that caused it is also __cause__."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def _detail(exc: BaseException) -> str:
    return ("%s: %s" % (type(exc).__name__, exc))[:_DETAIL_MAX]


def _network_error(exc: BaseException) -> DownloadError:
    """The DownloadError("network") for exc; raise it with "from exc" so the cause is kept."""
    return DownloadError("network", _detail(exc))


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
    """An HTTPError seen as a response, so a 404 reaches fetch_bytes() as a status and not as an exception."""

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


# ---- fetching ---------------------------------------------------------------------------------------


def _truncated() -> ConnectionError:
    return ConnectionError("the connection closed before the announced Content-Length was reached")


def _cut_short(response: Any, received: int) -> bool:
    """True when the body ended before the Content-Length the server announced.

    http.client reports a connection that dies mid-body as a clean end of data, not as an error, so a plain
    read() that returns nothing is not proof the server was done.
    """
    try:
        return received < int(response.headers.get("Content-Length"))
    except (TypeError, ValueError, AttributeError):
        return False  # no (usable) length announced: nothing to compare with


def fetch_bytes(url: str, opener: Opener, limit: int = 5_000_000) -> bytes:
    """GET url (https only) and return the body; one attempt, never more than limit bytes.

    Raises DownloadError: "insecure_url", "network", "http_<status>", or "size_mismatch" for a body over limit.
    """
    _require_https(url)
    try:
        response = opener(url, {"User-Agent": USER_AGENT})
    except _NETWORK_ERRORS as exc:
        raise _network_error(exc) from exc
    try:
        if response.status != 200:
            raise DownloadError("http_%d" % response.status)
        body = bytearray()
        while True:
            try:
                data = response.read(min(_CHUNK, limit - len(body) + 1))
            except _NETWORK_ERRORS as exc:
                raise _network_error(exc) from exc
            if not data:
                if _cut_short(response, len(body)):
                    cut = _truncated()
                    raise _network_error(cut) from cut
                return bytes(body)
            body += data
            if len(body) > limit:
                raise DownloadError("size_mismatch")
    finally:
        response.close()
