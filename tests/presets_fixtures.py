"""Shared builders for the preset tools' tests (make_preset.py, check_presets.py): a small repo root, a Kodi profile,
and the official index the fake network serves. Importing this puts tools/ on sys.path (through hub_fakes).

Plain builder functions, so each test module wraps them in its own fixtures and no fixture names leak between
test files or clash with the conftest ones.
"""

import gzip
import json
import os
from typing import Iterable, List, Optional, Tuple

import hub_fakes  # noqa: F401  (puts tools/ on sys.path)
from hub_fakes import REPO, FakeNet, addon_xml, index_xml

__all__ = ["TIERS", "OFFICIAL", "NET", "CATEGORIES", "GUISETTINGS", "UMBRELLA_SETTINGS", "build_repo_root",
           "build_profile", "write_addon", "write_text", "write_json", "settings_xml"]

TIERS = (("nexus", "19.90.0", "20.89.99"), ("omega", "20.90.0", "21.89.99"), ("piers", "21.90.0", None))
OFFICIAL = {name: "https://mirrors.example/%s/addons.xml.gz" % name for name, _lo, _hi in TIERS}
BUILTIN = ["skin.estuary", "resource.language.en_gb", "inputstream.adaptive"]

NET = FakeNet({OFFICIAL["omega"]: gzip.compress(index_xml(
    addon_xml("skin.confluence", "5.0"),
    addon_xml("resource.language.el_gr", "11.0"),
    addon_xml("service.subtitles.greeksubs", "1.0"),
))})

CATEGORIES = {
    "schema": 1,
    "categories": ["live", "series", "movies", "sports", "kids", "subtitles", "tools"],
    "addons": {
        "plugin.video.alivegr": "live",
        "plugin.video.umbrella": "movies",
        "plugin.video.seren": "movies",
        "service.subtitles.subtitles.gr": "subtitles",
        "service.subtitles.greeksubs": "subtitles",
    },
}

# (setting id, text, default?) as Kodi writes guisettings.xml.
GUISETTINGS = [
    ("lookandfeel.skin", "skin.confluence", False),
    ("locale.language", "resource.language.en_gb", True),
    ("locale.country", "USA (12h)", True),
    ("subtitles.languages", "English,Greek", False),
    ("subtitles.fontsize", "44", False),
    ("subtitles.custompath", "/Users/x", False),
    ("subtitles.height", "28", True),
    ("general.addonupdates", "2", False),
    ("audiooutput.audiodevice", "X", False),
    ("services.webserver", "true", False),
    ("videoplayer.seekdelay", "750", True),
]

# (setting id, text, default?) in Umbrella's v2-format settings.xml.
UMBRELLA_SETTINGS = [
    ("sources.timeout", "30", False),
    ("trakt.token", "abc", False),
    ("appearance.theme", "0", True),
]

# addon folder -> required addon ids
_PROFILE_ADDONS = [
    ("plugin.video.umbrella", ["script.module.requests"]),
    ("plugin.video.alivegr", ["script.module.tulip"]),
    ("plugin.video.seren", ["context.seren"]),
    ("context.seren", []),
    ("script.module.requests", []),
    ("script.module.tulip", []),
    ("plugin.video.thecrew", []),
    ("service.subtitles.greeksubs", []),
    ("skin.confluence", []),
    ("resource.language.el_gr", []),
    ("repository.umbrella", []),
    ("plugin.program.vagval", []),
]


def write_text(path: str, data) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def write_json(path: str, doc) -> str:
    return write_text(path, json.dumps(doc, indent=2, ensure_ascii=False))


def settings_xml(settings: Iterable[Tuple[str, str, bool]], extra: str = "") -> str:
    """A v2-format settings file (guisettings.xml or an addon's settings.xml); extra is appended raw."""
    lines = ['<settings version="2">']
    for setting_id, text, default in settings:
        lines.append('    <setting id="%s"%s>%s</setting>' % (setting_id, ' default="true"' if default else "", text))
    if extra:
        lines.append(extra)
    lines.append("</settings>")
    return "\n".join(lines) + "\n"


def write_addon(home: str, folder: str, addon_id: Optional[str] = None, requires: Iterable[str] = (),
                files: Iterable[str] = ()) -> None:
    base = os.path.join(home, "addons", folder)
    write_text(os.path.join(base, "addon.xml"),
               addon_xml(addon_id or folder, "1.0.0", requires=[(r, None, False) for r in requires]))
    for name in files:
        write_text(os.path.join(base, name), b"\0")


def build_repo_root(base: str, tiers=TIERS) -> str:
    """hub/sources.json (tiers nexus/omega/piers, sources umbrella and twilight0), two Hub indexes, our own two
    indexes, presets/categories.json and builds/keepmap.json (the real one plus Umbrella's trakt.token)."""
    root = os.path.join(base, "repo-root")
    sources = {
        "schema": 1, "base_url": "https://vagval.com/repo.vagval/hub/",
        "tiers": [{"name": name, "minversion": lo, "maxversion": hi, "official": OFFICIAL[name]}
                  for name, lo, hi in tiers],
        "owners": {}, "overrides": [], "builtin": BUILTIN,
        "sources": [
            {"name": "umbrella", "kind": "feed", "pick": ["plugin.video.umbrella"],
             "dirs": [{"name": "omega", "minversion": "20.90.0", "info": "https://umb.example/omega/zips/addons.xml",
                       "datadir": "https://umb.example/omega/zips/"}]},
            {"name": "twilight0", "kind": "feed", "pick": ["plugin.video.alivegr"],
             "dirs": [{"name": "main", "info": "https://tw.example/zips/addons.xml",
                       "datadir": "https://tw.example/zips/"}]},
        ],
    }
    write_json(os.path.join(root, "hub", "sources.json"), sources)
    write_text(os.path.join(root, "hub", "umbrella-omega-omega", "addons.xml"),
               index_xml(addon_xml("plugin.video.umbrella", "6.7.0")))
    write_text(os.path.join(root, "hub", "twilight0-main-omega", "addons.xml"),
               index_xml(addon_xml("plugin.video.alivegr", "2.0.0"),
                         addon_xml("service.subtitles.subtitles.gr", "1.2.0")))
    write_text(os.path.join(root, "repo", "zips", "addons.xml"), index_xml(addon_xml("repository.vagval", "1.5")))
    write_text(os.path.join(root, "matrix", "zips", "addons.xml"),
               index_xml(addon_xml("plugin.video.seren", "3.0.0"), addon_xml("plugin.program.vagval", "2.0.0")))
    write_json(os.path.join(root, "presets", "categories.json"), CATEGORIES)
    with open(os.path.join(REPO, "builds", "keepmap.json"), encoding="utf-8") as fh:
        keepmap = json.load(fh)
    keepmap["addons"]["plugin.video.umbrella"] = {"store": "xml", "settings": ["trakt.token"]}
    write_json(os.path.join(root, "builds", "keepmap.json"), keepmap)
    return root


def build_profile(base: str, guisettings: Optional[List[Tuple[str, str, bool]]] = None,
                  umbrella_extra: str = "") -> str:
    """A Kodi home: addons/ (umbrella, alivegr, seren and their dependencies, thecrew, greeksubs, Confluence, the
    Greek language, a repository, the wizard and a binary inputstream.adaptive), guisettings.xml, Confluence's
    settings and Umbrella's settings (umbrella_extra is added raw to Umbrella's settings.xml)."""
    home = os.path.join(base, "kodi-home")
    for folder, requires in _PROFILE_ADDONS:
        write_addon(home, folder, requires=requires)
    write_addon(home, "inputstream.adaptive", files=["inputstream.adaptive.dll"])
    write_text(os.path.join(home, "userdata", "guisettings.xml"),
               settings_xml(GUISETTINGS if guisettings is None else guisettings))
    write_text(os.path.join(home, "userdata", "addon_data", "skin.confluence", "settings.xml"),
               '<settings version="2">\n'
               '    <setting id="autoscroll" type="bool">true</setting>\n'
               '    <setting id="homepath" type="string">x</setting>\n'
               "</settings>\n")
    write_text(os.path.join(home, "userdata", "addon_data", "plugin.video.umbrella", "settings.xml"),
               settings_xml(UMBRELLA_SETTINGS, umbrella_extra))
    return home
