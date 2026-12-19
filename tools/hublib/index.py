"""Render, validate, read and write our own canonical addons.xml + addons.xml.md5."""
import copy
import hashlib
import os
import xml.etree.ElementTree as ET
from typing import Dict, Iterable, Optional

from .feeds import AddonEntry, parse_index

METADATA_POINTS = ("xbmc.addon.metadata", "kodi.addon.metadata")
HEADER = b'<?xml version="1.0" encoding="UTF-8"?>\n<addons>\n'
FOOTER = b"</addons>\n"


class InvalidIndex(Exception):
    pass


def _serialize(entry: AddonEntry) -> bytes:
    el = copy.deepcopy(entry.element)
    el.tail = None
    if entry.path:
        ext = None
        for e in el.findall("extension"):
            if e.get("point") in METADATA_POINTS:
                ext = e
                break
        if ext is None:
            ext = ET.SubElement(el, "extension", {"point": "xbmc.addon.metadata"})
        p = ET.Element("path")
        p.text = entry.path
        ext.insert(0, p)
    return ET.tostring(el, encoding="unicode").encode("utf-8") + b"\n"


def render_index(entries: Iterable[AddonEntry]) -> bytes:
    parts = [HEADER]
    for entry in sorted(entries, key=lambda e: e.addon_id):
        parts.append(_serialize(entry))
    parts.append(FOOTER)
    return b"".join(parts)


def validate_index(data: bytes) -> None:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise InvalidIndex("index does not parse: %s" % e)
    if root.tag != "addons":
        raise InvalidIndex("root is <%s>, expected <addons>" % root.tag)
    for el in root.findall("addon"):
        if not el.get("id") or not el.get("version"):
            raise InvalidIndex("addon without id/version")


def md5_hex(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def write_index(hub_root: str, dir_name: str, data: bytes) -> bool:
    d = os.path.join(hub_root, dir_name)
    path = os.path.join(d, "addons.xml")
    md5_path = path + ".md5"
    digest = md5_hex(data)
    xml_same = False
    if os.path.exists(path):
        with open(path, "rb") as f:
            xml_same = f.read() == data
    md5_same = False
    if os.path.exists(md5_path):
        with open(md5_path, "r", encoding="ascii", errors="replace") as f:
            md5_same = f.read().strip() == digest
    if xml_same and md5_same:
        return False
    os.makedirs(d, exist_ok=True)
    if not xml_same:
        with open(path, "wb") as f:
            f.write(data)
    with open(md5_path, "w", encoding="ascii") as f:
        f.write(digest)
    return True


def read_index(hub_root: str, dir_name: str) -> Optional[Dict[str, AddonEntry]]:
    path = os.path.join(hub_root, dir_name, "addons.xml")
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return parse_index(f.read())
