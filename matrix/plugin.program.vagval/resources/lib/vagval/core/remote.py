"""Small remote JSON documents (presets, keep map, DNS help) with a last-good cache and a bundled fallback.

Order: fetch and parse (then cache the fetched bytes) -> cached copy -> bundled copy -> nothing. A page that
does not parse (a captive portal or proxy answering 200 with HTML) is never cached and never replaces a good
cached copy. Pure Python, no Kodi imports.
"""

from typing import Callable, Optional, Tuple, TypeVar

from .download import DownloadError
from .fs import FS

T = TypeVar("T")


def _read_parsed(fs: FS, parse: Callable[[bytes], T], path: Optional[str]) -> Optional[T]:
    """The parsed local file, or None when it is missing, unreadable or does not parse."""
    if not path:
        return None
    try:
        return parse(fs.read_bytes(path))
    except Exception:
        return None


def load_document(
    fs: FS,
    fetch: Callable[[], bytes],
    parse: Callable[[bytes], T],
    cache_path: str,
    bundled_path: Optional[str],
) -> Tuple[Optional[T], str, str]:
    """(document, source, fetch_error). source is "network", "cache", "bundled" or "" (nothing usable).

    fetch_error is "" when the fetch worked and parsed; else the DownloadError reason, "network" for an OSError,
    or "invalid" when the fetched bytes did not parse.
    """
    fetch_error = ""
    try:
        data = fetch()
    except DownloadError as exc:
        data, fetch_error = None, exc.reason
    except OSError:
        data, fetch_error = None, "network"
    if data is not None:
        try:
            doc = parse(data)
        except Exception:
            doc, fetch_error = None, "invalid"
        else:
            try:
                fs.write_bytes(cache_path, data)
            except OSError:
                pass  # the cache is only a convenience
            return doc, "network", ""
    for source, path in (("cache", cache_path), ("bundled", bundled_path)):
        doc = _read_parsed(fs, parse, path)
        if doc is not None:
            return doc, source, fetch_error
    return None, "", fetch_error
