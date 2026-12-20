"""Shared test helpers. Every test file imports this first (sets up sys.path)."""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools"))

import io
import zipfile
from typing import Dict, List, Optional, Set, Tuple
from xml.sax.saxutils import escape, quoteattr

from hublib.feeds import FeedError

__all__ = ["REPO", "KODI_UA", "addon_xml", "index_xml", "make_zip", "FakeNet"]

# The Kodi User-Agent the redwizard source sends (hub/sources.json).
KODI_UA = ("Kodi/21.3 (Windows NT 10.0; Win64; x64) App_Bitness/64 "
           "Version/21.3-(21.3.0)-Git:20251031")


def addon_xml(id, version, requires=(), path=None, summary="") -> bytes:
    """Minimal <addon>. requires: (addon_id, version_or_None, optional_bool) tuples."""
    out = ['<addon id=%s version=%s name=%s provider-name="t">'
           % (quoteattr(id), quoteattr(version), quoteattr(id))]
    if requires:
        out.append("<requires>")
        for rid, rver, opt in requires:
            attrs = "addon=%s" % quoteattr(rid)
            if rver is not None:
                attrs += " version=%s" % quoteattr(rver)
            if opt:
                attrs += ' optional="true"'
            out.append("<import %s/>" % attrs)
        out.append("</requires>")
    out.append('<extension point="xbmc.addon.metadata">')
    out.append("<summary lang=\"en_GB\">%s</summary>" % escape(summary))
    if path is not None:
        out.append("<path>%s</path>" % escape(path))
    out.append("</extension></addon>")
    return "".join(out).encode("utf-8")


def index_xml(*addons: bytes) -> bytes:
    return b'<?xml version="1.0" encoding="UTF-8"?>\n<addons>' + b"".join(addons) + b"</addons>"


def make_zip(members: Dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


class FakeNet:
    """Zip checks: ok_urls answer "ok", unknown_urls "unknown", everything else "missing".

    agents records ("fetch" or "check", url, user_agent) for every request."""

    def __init__(self, pages: Dict[str, bytes], ok_urls: Optional[Set[str]] = None,
                 folders: Optional[Dict[Tuple[str, str], List[str]]] = None,
                 unknown_urls: Optional[Set[str]] = None,
                 missing_urls: Optional[Set[str]] = None):
        self.pages = pages
        self.ok_urls = ok_urls if ok_urls is not None else set()
        self.folders = folders if folders is not None else {}
        self.unknown_urls = unknown_urls if unknown_urls is not None else set()
        self.missing_urls = missing_urls if missing_urls is not None else set()
        self.fetched: List[str] = []
        self.agents: List[Tuple[str, str, Optional[str]]] = []

    def fetch(self, url: str, user_agent: Optional[str] = None) -> bytes:
        self.fetched.append(url)
        self.agents.append(("fetch", url, user_agent))
        if url not in self.pages:
            raise FeedError("not found: " + url)
        return self.pages[url]

    def url_status(self, url: str, user_agent: Optional[str] = None) -> str:
        self.agents.append(("check", url, user_agent))
        if url in self.ok_urls:
            return "ok"
        if url in self.unknown_urls:
            return "unknown"
        return "missing"

    def list_folder(self, github_repo: str, folder: str) -> List[str]:
        try:
            return self.folders[(github_repo, folder)]
        except KeyError:
            raise FeedError("no folder %s/%s" % (github_repo, folder))
