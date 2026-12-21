"""Parse Kodi addon indexes / addon.xml, pick zips in folder listings, network client."""
import gzip
import http.client
import io
import json
import os
import re
import socket
import urllib.error
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from .kodiversion import compare

USER_AGENT = "repo.vagval-hub"
TIMEOUT = 30
# Versions end up in zip URLs, indexes and version comparisons; anything else is refused.
_VERSION_RE = re.compile(r"[0-9A-Za-z.+~:_-]{1,64}")


class FeedError(Exception):
    pass


@dataclass(frozen=True)
class Requirement:
    addon_id: str
    version: Optional[str]
    optional: bool


@dataclass
class AddonEntry:
    addon_id: str
    version: str
    element: ET.Element
    requires: List[Requirement]
    path: Optional[str] = None


def _entry_from_element(el: ET.Element) -> AddonEntry:
    addon_id = el.get("id")
    version = el.get("version")
    if not addon_id or not version:
        raise FeedError("addon element without id/version")
    if not _VERSION_RE.fullmatch(version):
        raise FeedError("%s: unusable version %r" % (addon_id, version[:80]))
    requires = []
    for imp in el.findall("./requires/import"):
        rid = imp.get("addon")
        if rid:
            requires.append(Requirement(rid, imp.get("version"),
                                        (imp.get("optional") or "").lower() == "true"))
    path = None
    for ext in el.findall("extension"):
        for p in ext.findall("path"):
            if path is None and p.text and p.text.strip():
                path = p.text.strip()
            ext.remove(p)
    return AddonEntry(addon_id, version, el, requires, path)


def _decode(data: bytes) -> bytes:
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError, zlib.error) as e:
            raise FeedError("bad gzip data: %s" % e)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data


def _parse_xml(data: bytes) -> ET.Element:
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise FeedError("invalid XML: %s" % e)


def parse_index(data: bytes) -> Dict[str, AddonEntry]:
    root = _parse_xml(_decode(data))
    if root.tag != "addons":
        raise FeedError("expected <addons> root, got <%s>" % root.tag)
    out: Dict[str, AddonEntry] = {}
    for el in root.findall("addon"):
        entry = _entry_from_element(el)
        cur = out.get(entry.addon_id)
        if cur is None or compare(entry.version, cur.version) > 0:
            out[entry.addon_id] = entry
    return out


def parse_addon_xml(data: bytes, path: Optional[str] = None) -> AddonEntry:
    root = _parse_xml(_decode(data))
    if root.tag != "addon":
        raise FeedError("expected <addon> root, got <%s>" % root.tag)
    entry = _entry_from_element(root)
    if path is not None:
        entry.path = path
    return entry


def newest_zip(filenames: Iterable[str], addon_id: str) -> Optional[Tuple[str, str]]:
    pat = re.compile(r"%s-([0-9][0-9A-Za-z.+~-]*)\.zip" % re.escape(addon_id))
    best: Optional[Tuple[str, str]] = None
    for name in filenames:
        m = pat.fullmatch(name)
        if m and (best is None or compare(m.group(1), best[1]) > 0):
            best = (name, m.group(1))
    return best


def addon_xml_from_zip(data: bytes, addon_id: str) -> bytes:
    member = "%s/addon.xml" % addon_id
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return z.read(member)
    except KeyError:
        raise FeedError("%s not found in zip" % member)
    except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError) as e:
        raise FeedError("bad zip: %s" % e)


def on_host(host: str, url: str) -> bool:
    """True if url is an http(s) URL on host or on a subdomain of it (github.com:
    codeload.github.com, where GitHub sends its archive zips)."""
    parts = urllib.parse.urlsplit(url)
    target = (parts.hostname or "").lower()
    host = host.lower()
    return (parts.scheme in ("http", "https") and bool(target)
            and (target == host or target.endswith("." + host)))


class _OnHostRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to the first request's host or a subdomain of it. Any
    other redirect ends the request with an HTTPError carrying the redirect's status,
    before the other host is contacted."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not on_host(req.origin_req_host, newurl):
            raise urllib.error.HTTPError(
                req.full_url, code, "%s - redirect to another host not followed: %s"
                % (msg, newurl), headers, fp)
        return urllib.request.HTTPRedirectHandler.redirect_request(
            self, req, fp, code, msg, headers, newurl)


class Net:
    def _open(self, req: urllib.request.Request):
        """Index fetches follow every redirect: mirrors.kodi.tv sends the official
        index to a mirror's host."""
        return urllib.request.urlopen(req, timeout=TIMEOUT)

    def _check(self, req: urllib.request.Request):
        """Zip checks follow redirects only on the zip's own host (_OnHostRedirects)."""
        return urllib.request.build_opener(_OnHostRedirects).open(req, timeout=TIMEOUT)

    def fetch(self, url: str, headers: Optional[Dict[str, str]] = None,
              user_agent: Optional[str] = None) -> bytes:
        """GET url. user_agent replaces the hub's own User-Agent."""
        h = {"User-Agent": user_agent or USER_AGENT}
        h.update(headers or {})
        try:
            with self._open(urllib.request.Request(url, headers=h)) as r:
                return r.read()
        except (urllib.error.URLError, http.client.HTTPException, socket.timeout, OSError, ValueError) as e:
            raise FeedError("fetch %s failed: %s" % (url, e))

    def url_status(self, url: str, user_agent: Optional[str] = None) -> str:
        """"ok" (2xx), "missing" (404/410) or "unknown" (anything else: timeout, 5xx,
        429, connection error, or a redirect to another host, which is not followed:
        repo.redwizard.xyz sends a non-Kodi User-Agent to google.com). HEAD first; GET
        of one byte if HEAD is refused. user_agent replaces the hub's own User-Agent."""
        def attempt(method: str, extra: Dict[str, str]) -> Optional[int]:
            h = {"User-Agent": user_agent or USER_AGENT}
            h.update(extra)
            try:
                with self._check(urllib.request.Request(url, headers=h, method=method)) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
            except (urllib.error.URLError, http.client.HTTPException, socket.timeout, OSError, ValueError):
                return None

        status = attempt("HEAD", {})
        if status in (403, 405):
            status = attempt("GET", {"Range": "bytes=0-0"})
        if status is not None and 200 <= status < 300:
            return "ok"
        if status in (404, 410):
            return "missing"
        return "unknown"

    def list_folder(self, github_repo: str, folder: str) -> List[str]:
        url = "https://api.github.com/repos/%s/contents/%s" % (github_repo, urllib.parse.quote(folder.strip("/")))
        headers = {"Accept": "application/vnd.github+json"}
        token = os.environ.get("GITHUB_TOKEN")
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            items = json.loads(self.fetch(url, headers).decode("utf-8"))
        except ValueError as e:
            raise FeedError("bad listing for %s/%s: %s" % (github_repo, folder, e))
        if not isinstance(items, list):
            raise FeedError("%s/%s is not a folder" % (github_repo, folder))
        return [i["name"] for i in items
                if isinstance(i, dict) and i.get("type") == "file" and "name" in i]
