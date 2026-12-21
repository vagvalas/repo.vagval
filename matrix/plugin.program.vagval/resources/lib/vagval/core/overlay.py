"""The settings overlay: the id -> value pairs a build owner chose, merged into a device's own guisettings.xml.

A build never ships a whole guisettings.xml. Pure Python, no Kodi imports.
"""

import xml.etree.ElementTree as ET
from typing import Dict, Optional

from .rules import is_device_setting, is_excluded_setting

_DECLARATION = b'<?xml version="1.0" encoding="utf-8"?>\n'
_INDENT = "\n    "


def _parse_settings(guisettings_xml: bytes) -> ET.Element:
    try:
        root = ET.fromstring(guisettings_xml)
    except ET.ParseError as exc:
        raise ValueError("guisettings.xml is not valid XML: %s" % exc)
    if root.tag != "settings":
        raise ValueError("guisettings.xml root element is <%s>, not <settings>" % root.tag)
    return root


def extract_overlay(guisettings_xml: bytes) -> Dict[str, str]:
    """The settings the owner changed: every non-default setting except device and login/remote-access ones.

    Raises ValueError for unusable XML.
    """
    overlay = {}  # type: Dict[str, str]
    for setting in _parse_settings(guisettings_xml).findall("setting"):
        setting_id = setting.get("id")
        if not setting_id or setting.get("default") == "true" or is_excluded_setting(setting_id):
            continue
        overlay[setting_id] = setting.text or ""
    return overlay


def merge_overlay(guisettings_xml: Optional[bytes], overlay: Dict[str, str]) -> bytes:
    """The device's guisettings.xml with the overlay applied; settings the overlay does not name are kept as they are.

    guisettings_xml is None (or blank) when the device has none yet. Overlay ids that is_excluded_setting
    names are ignored. A setting the overlay sets loses its default="true" mark. Raises ValueError when
    guisettings_xml is not a usable guisettings.xml.
    """
    if guisettings_xml is None or not guisettings_xml.strip():
        root = ET.Element("settings", {"version": "2"})
    else:
        root = _parse_settings(guisettings_xml)

    wanted = {k: v for k, v in overlay.items() if not is_excluded_setting(k)}
    seen = set()
    for setting in root.findall("setting"):
        setting_id = setting.get("id")
        if setting_id in wanted:
            setting.text = wanted[setting_id]
            setting.attrib.pop("default", None)
            seen.add(setting_id)
    for setting_id, value in wanted.items():
        if setting_id not in seen:
            ET.SubElement(root, "setting", {"id": setting_id}).text = value

    return _serialise(root)


def device_settings_only(guisettings_xml: Optional[bytes]) -> bytes:
    """A guisettings.xml holding only the device's own settings (rules.is_device_setting), as they were.

    What a FULL reset leaves: the audio output, screen and the other device entries keep their text, their
    default="true" mark and every other attribute; Kodi fills in the defaults for the rest on its next start.
    guisettings_xml is None (or blank) when the device has none: the result is an empty <settings version="2" />.
    Raises ValueError when guisettings_xml is not a usable guisettings.xml.
    """
    if guisettings_xml is None or not guisettings_xml.strip():
        return _serialise(ET.Element("settings", {"version": "2"}))
    device = _parse_settings(guisettings_xml)
    root = ET.Element(device.tag, dict(device.attrib))
    for setting in device.findall("setting"):
        if is_device_setting(setting.get("id") or ""):
            root.append(setting)
    return _serialise(root)


def _serialise(root: ET.Element) -> bytes:
    """guisettings.xml bytes: the declaration, then one setting per line, like Kodi writes it.

    Only whitespace between elements changes, never a value.
    """
    children = list(root)
    root.text = _INDENT if children else None
    for index, child in enumerate(children):
        child.tail = _INDENT if index < len(children) - 1 else "\n"
    return _DECLARATION + ET.tostring(root, encoding="unicode").encode("utf-8")
