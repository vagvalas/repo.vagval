"""Render the repository.vagval addon.xml with one <dir> per hub dir."""
import xml.etree.ElementTree as ET
from typing import List, Optional

from .config import HubDir

PUBLIC_BASE = "https://vagval.com/repo.vagval/"
HUB_NAME = "VagVal Hub"
_DECLARATION = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_URL_TAGS = ("info", "checksum", "datadir")


def _strip_whitespace(elem: ET.Element) -> None:
    """Drop formatting-only text/tail so indentation is path-independent."""
    if elem.text is not None and not elem.text.strip() and len(elem):
        elem.text = None
    for child in elem:
        _strip_whitespace(child)
        if child.tail is not None and not child.tail.strip():
            child.tail = None


def _indent(elem: ET.Element, level: int = 0) -> None:
    """3.8 fallback with the same output as ET.indent(space='    ')."""
    pad = "\n" + level * "    "
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = pad + "    "
        for child in elem:
            _indent(child, level + 1)
            if not child.tail or not child.tail.strip():
                child.tail = pad + "    "
        last = elem[-1]
        last.tail = pad
    elif level and (not elem.tail or not elem.tail.strip()):
        elem.tail = pad


def _hub_dir_element(d: HubDir, hub_base_url: str) -> ET.Element:
    attrs = {"minversion": d.minversion}
    if d.maxversion is not None:
        attrs["maxversion"] = d.maxversion
    el = ET.Element("dir", attrs)
    base = "%s%s/addons.xml" % (hub_base_url, d.name)
    ET.SubElement(el, "info").text = base
    ET.SubElement(el, "checksum").text = base + ".md5"
    ET.SubElement(el, "datadir").text = d.datadir
    return el


def render_repository_addon(current: bytes, dirs: List[HubDir],
                            hub_base_url: str, version: str,
                            local_base: Optional[str] = None) -> bytes:
    root = ET.fromstring(current)
    _strip_whitespace(root)
    root.set("version", version)
    root.set("name", HUB_NAME)

    repo = root.find("extension[@point='xbmc.addon.repository']")
    if repo is None:
        raise ValueError("addon.xml has no xbmc.addon.repository extension")
    repo.set("name", HUB_NAME)
    for old in list(repo.findall("dir")):
        info = old.find("info")
        if info is not None and (info.text or "").startswith(hub_base_url):
            repo.remove(old)
    for d in dirs:
        repo.append(_hub_dir_element(d, hub_base_url))

    meta = root.find("extension[@point='xbmc.addon.metadata']")
    if meta is None:
        meta = ET.SubElement(root, "extension",
                             {"point": "xbmc.addon.metadata"})
    summary = meta.find("summary")
    if summary is None:
        summary = ET.Element("summary")
        meta.insert(0, summary)
    summary.text = HUB_NAME

    if local_base is not None:
        for d in repo.findall("dir"):
            for tag in _URL_TAGS:
                el = d.find(tag)
                if el is not None and (el.text or "").startswith(PUBLIC_BASE):
                    el.text = local_base + el.text[len(PUBLIC_BASE):]

    if hasattr(ET, "indent"):
        ET.indent(root, space="    ")
    else:
        _indent(root)
    return _DECLARATION + ET.tostring(root, encoding="utf-8") + b"\n"
