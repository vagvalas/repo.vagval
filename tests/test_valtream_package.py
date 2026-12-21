# -*- coding: utf-8 -*-
"""Static checks on the addon folder: metadata, strings, Python 3.8 syntax, nothing secret."""
import ast
import os
import re
from xml.etree import ElementTree

from valtream_helpers import ADDON

LANG = os.path.join(ADDON, "resources", "language")


def _py_files():
    for root, _dirs, files in os.walk(ADDON):
        for name in files:
            if name.endswith(".py"):
                yield os.path.join(root, name)


def _po(lang):
    with open(os.path.join(LANG, "resource.language.%s" % lang, "strings.po"),
              encoding="utf-8") as f:
        text = f.read()
    return dict((int(i), (mid, mstr)) for i, mid, mstr in re.findall(
        r'msgctxt "#(\d+)"\nmsgid "((?:[^"\\]|\\.)*)"\nmsgstr "((?:[^"\\]|\\.)*)"', text))


def test_addon_xml():
    root = ElementTree.parse(os.path.join(ADDON, "addon.xml")).getroot()
    assert root.get("id") == "plugin.video.valtream" == os.path.basename(ADDON)
    assert root.get("name") == "Val TV"
    assert re.match(r"^\d+\.\d+\.\d+$", root.get("version"))
    imports = [i.get("addon") for i in root.iter("import")]
    assert imports == ["xbmc.python"]
    points = [e.get("point") for e in root.iter("extension")]
    assert "xbmc.python.pluginsource" in points and "xbmc.service" in points
    meta = [e for e in root.iter("extension") if e.get("point") == "xbmc.addon.metadata"][0]
    assert meta.find("license").text == "GPL-3.0-or-later"
    for asset in meta.find("assets"):
        assert os.path.exists(os.path.join(ADDON, asset.text)), asset.text


def test_python_38_syntax():
    for path in _py_files():
        with open(path, encoding="utf-8") as f:
            ast.parse(f.read(), path, feature_version=(3, 8))


def test_no_newer_stdlib_calls():
    banned = [r"\.removeprefix\(", r"\.removesuffix\(", r"functools\.cache\b", r"zoneinfo",
              r"\blist\[", r"\bdict\[", r"\btuple\[", r"(?m)^\s*match\s+\w+:"]
    for path in _py_files():
        with open(path, encoding="utf-8") as f:
            src = f.read()
        for pat in banned:
            assert not re.search(pat, src), (path, pat)


def test_every_string_id_exists_in_both_languages():
    en, el = _po("en_gb"), _po("el_gr")
    assert set(en) == set(el)
    assert all(mstr for _mid, mstr in el.values()), "untranslated Greek strings"
    used = set()
    sources = list(_py_files()) + [os.path.join(ADDON, "resources", "settings.xml")]
    for path in sources:
        with open(path, encoding="utf-8") as f:
            used |= set(int(n) for n in re.findall(r"\b(3[0-2]\d{3})\b", f.read()))
    missing = sorted(used - set(en))
    assert not missing, missing
    # format placeholders match between languages
    for sid, (mid, mstr) in el.items():
        assert re.findall(r"%[sd]", mid) == re.findall(r"%[sd]", mstr), sid


def test_settings_xml_parses_and_password_is_hidden():
    root = ElementTree.parse(os.path.join(ADDON, "resources", "settings.xml")).getroot()
    ids = [s.get("id") for s in root.iter("setting")]
    assert {"server", "username", "password", "category_filter", "hide_adult"} <= set(ids)
    pw = [s for s in root.iter("setting") if s.get("id") == "password"][0]
    assert pw.find("control").find("hidden").text == "true"


def test_ships_no_provider_or_credentials():
    allowed = ("example.com", "github.com/vagvalas", "gnu.org", "fsf.org")
    for root, dirs, files in os.walk(ADDON):
        dirs[:] = [d for d in dirs if d != "__pycache__"]  # made by the test run, never shipped
        for name in files:
            if name.endswith((".png", ".jpg", ".pyc", ".pyo")):
                continue
            with open(os.path.join(root, name), encoding="utf-8", errors="replace") as f:
                text = f.read()
            for url in re.findall(r"https?://[^\s\"'<>)]+", text):
                assert any(a in url for a in allowed), (name, url)


def test_old_settings_stay_defined_for_the_upgrade():
    """Kodi drops values of settings no longer defined: the 1.1 login could not be migrated."""
    import sys
    sys.path.insert(0, os.path.join(ADDON, "resources", "lib"))
    root = ElementTree.parse(os.path.join(ADDON, "resources", "settings.xml")).getroot()
    ids = dict((s.get("id"), s) for s in root.iter("setting"))
    for key in ("server", "username", "password", "stream_format", "category_filter",
                "hide_adult"):
        assert key in ids, key
        assert ids[key].find("level").text == "4", key  # hidden from the settings dialog
