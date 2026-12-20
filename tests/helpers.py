"""Shared test builders. Later tasks add more here."""

import json
import os
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from vagval.core.fs import LocalFS
from vagval.core.installer import InstallUI
from vagval.core.presetrun import PresetOps

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")

SEREN_SETTINGS = "userdata/addon_data/plugin.video.seren/settings.xml"

# Kodi's real Addons<N>.db table, and Fen Light's settings table.
ADDONS_DB_SCHEMA = (
    "CREATE TABLE installed (id INTEGER PRIMARY KEY, addonID TEXT UNIQUE, enabled BOOLEAN, installDate TEXT, "
    "lastUpdated TEXT, lastUsed TEXT, origin TEXT NOT NULL DEFAULT '', disabledReason INTEGER NOT NULL DEFAULT 0)"
)
FEN_SETTINGS_SCHEMA = (
    "CREATE TABLE settings (setting_id text not null unique, setting_type text, "
    "setting_default text, setting_value text)"
)


def write_zip(path, members: Dict[str, bytes]) -> str:
    """Write a zip at path holding members (name -> bytes) as given, unsafe names included; returns the path.

    A name ending in "/" becomes a directory entry.
    """
    path = str(path)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path


def _put(root: Path, rel: str, data: bytes) -> None:
    target = root.joinpath(*rel.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def _fixture(name: str) -> bytes:
    with open(os.path.join(FIXTURES, name), "rb") as fh:
        return fh.read()


def _sqlite(path: Path, statements, rows=()) -> None:
    """A real SQLite file at path: run the statements, then insert (sql, params) rows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(path))) as conn:
        for sql in statements:
            conn.execute(sql)
        for sql, params in rows:
            conn.execute(sql, params)
        conn.commit()


def make_profile(root: Path) -> str:
    """A small Kodi home (a profile with a Greek-named file, a binary addon, a login in Seren and Fen Light, caches).

    Returns the home path as a string. Logins: Seren's trakt.auth is "T" and Fen Light's rd.token is "abc".
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    put = lambda rel, data: _put(root, rel, data)  # noqa: E731

    put("addons/plugin.video.seren/addon.xml", _fixture("addon_xml/plugin.video.seren.xml"))
    put("addons/plugin.video.seren/seren.py", b"print('seren')\n")
    put("addons/skin.estuary/addon.xml", _fixture("addon_xml/skin.estuary.xml"))
    put("addons/repository.vagval/addon.xml", _fixture("addon_xml/repository.vagval.xml"))
    put("addons/inputstream.adaptive/addon.xml", _fixture("addon_xml/inputstream.adaptive.xml"))
    put("addons/inputstream.adaptive/inputstream.adaptive.dll", b"MZ native")
    put(
        "addons/plugin.program.vagval/addon.xml",
        b'<addon id="plugin.program.vagval" version="2.0.0" name="VagVal Wizard"/>',
    )
    put("addons/packages/old.zip", b"PK old package")

    put("userdata/guisettings.xml", _fixture("guisettings.xml"))
    put("userdata/favourites.xml", b"<favourites />\n")
    put("userdata/sources.xml", b"<sources />\n")
    put("userdata/RssFeeds.xml", b"<rssfeeds />\n")

    _sqlite(
        root / "userdata" / "Database" / "Addons33.db",
        [ADDONS_DB_SCHEMA],
        [
            ("INSERT INTO installed (addonID, enabled, origin) VALUES (?, 1, ?)", (addon, origin))
            for addon, origin in (
                ("plugin.video.seren", "repository.vagval"),
                ("skin.estuary", "repository.xbmc.org"),
                ("inputstream.adaptive", "b6a50484-93a0-4afb-a01c-8d17e059feda"),
            )
        ],
    )
    put("userdata/Database/MyVideos131.db", b"my video library")
    put("userdata/Database/Textures13.db", b"texture cache")
    put("userdata/Thumbnails/0/a.jpg", b"jpeg")

    put(
        "userdata/addon_data/plugin.video.seren/settings.xml",
        b'<settings version="2">\n'
        b'    <setting id="trakt.auth">T</setting>\n'
        b'    <setting id="general.playstyle">1</setting>\n'
        b"</settings>\n",
    )
    put("userdata/addon_data/plugin.video.seren/λίστα.json", b'{"list": []}')
    put("userdata/addon_data/plugin.video.seren/cache.db", b"seren cache")
    _sqlite(
        root / "userdata" / "addon_data" / "plugin.video.fenlight" / "databases" / "settings.db",
        [FEN_SETTINGS_SCHEMA],
        [
            ("INSERT INTO settings VALUES (?, 'string', ?, ?)", ("rd.token", "empty_setting", "abc")),
            ("INSERT INTO settings VALUES (?, 'string', ?, ?)", ("trakt.user", "empty_setting", "empty_setting")),
            ("INSERT INTO settings VALUES (?, 'string', ?, ?)", ("results.sort_type", "0", "1")),
        ],
    )
    put("userdata/addon_data/plugin.video.fenlight/databases/maincache.db", b"fen cache")
    put("userdata/addon_data/skin.estuary/settings.xml", b'<settings version="2" />\n')
    put("userdata/addon_data/plugin.program.vagval/install.json", b"{}")

    put("kodi.log", b"log line\n")
    return str(root)


def _addon_xml(addon: str, *requires: str) -> bytes:
    """A minimal addon.xml requiring the given ids; a required id ending in "?" is an optional import."""
    imports = "".join(
        '<import addon="%s" version="1.0.0"%s/>' % (r.rstrip("?"), ' optional="true"' if r.endswith("?") else "")
        for r in requires
    )
    return ('<addon id="%s" version="1.0.0"><requires>%s</requires></addon>' % (addon, imports)).encode("utf-8")


RESET_GUISETTINGS = (
    b'<?xml version="1.0" encoding="utf-8"?>\n'
    b'<settings version="2">\n'
    b'    <setting id="audiooutput.audiodevice">ALSA:hw</setting>\n'
    b'    <setting id="videoscreen.resolution" default="true">16</setting>\n'
    b'    <setting id="locale.language">resource.language.el_gr</setting>\n'
    b'    <setting id="lookandfeel.skin">skin.confluence</setting>\n'
    b'    <setting id="services.webserver">true</setting>\n'
    b"</settings>\n"
)


def make_reset_home(root: Path) -> Tuple[str, str]:
    """A Kodi home for the smart and FULL reset tests in root/"home", and Kodi's temp folder in root/"temp".

    The same layout FakeKodi.reset(root) uses. Returns (home, temp) as strings. Addons: the wizard, its repository and
    certifi; a binary inputstream.adaptive; skin.confluence and its helper; a Greek language resource; AliveGR,
    Umbrella and Seren with their modules; broken.addon (addon.xml cannot be parsed), no.addon.xml (no addon.xml) and
    addons/packages/old.zip. Userdata: a guisettings.xml with device, language, skin and remote-access settings,
    favourites, sources, a keymap, the library databases, a texture cache, and addon_data for some of the addons, a
    leftover (plugin.video.gone) and the wizard. Seren's trakt.auth is "T".
    """
    root = Path(root)
    home, temp = root / "home", root / "temp"
    put = lambda rel, data: _put(home, rel, data)  # noqa: E731

    for addon, requires in (
        ("plugin.program.vagval", ("script.module.certifi",)),
        ("script.module.certifi", ()),
        ("skin.confluence", ("script.module.skinhelper",)),
        ("script.module.skinhelper", ()),
        ("resource.language.el_gr", ()),
        ("plugin.video.alivegr", ("script.module.tulip", "resource.images.alivegr.artwork")),
        ("script.module.tulip", ("script.module.six",)),
        ("script.module.six", ()),
        ("resource.images.alivegr.artwork", ()),
        ("plugin.video.umbrella", ("xbmc.python", "script.module.requests", "script.module.cocoscrapers?")),
        ("script.module.requests", ()),
        ("script.module.cocoscrapers", ()),
    ):
        put("addons/%s/addon.xml" % addon, _addon_xml(addon, *requires))
    put("addons/repository.vagval/addon.xml", _fixture("addon_xml/repository.vagval.xml"))
    put("addons/inputstream.adaptive/addon.xml", _fixture("addon_xml/inputstream.adaptive.xml"))
    put("addons/inputstream.adaptive/inputstream.adaptive.dll", b"MZ native")
    put("addons/plugin.video.seren/addon.xml", _fixture("addon_xml/plugin.video.seren.xml"))
    put("addons/broken.addon/addon.xml", b"<addon id=")
    put("addons/no.addon.xml/readme.txt", b"not an addon\n")
    put("addons/packages/old.zip", b"PK old package")

    put("userdata/guisettings.xml", RESET_GUISETTINGS)
    put("userdata/favourites.xml", b"<favourites />\n")
    put("userdata/sources.xml", b"<sources />\n")
    put("userdata/keymaps/keyboard.xml", b"<keymap />\n")
    _sqlite(home / "userdata" / "Database" / "Addons33.db", [ADDONS_DB_SCHEMA])
    put("userdata/Database/MyVideos131.db", b"my video library")
    put("userdata/Database/MyMusic83.db", b"my music library")
    put("userdata/Database/Textures13.db", b"texture cache")
    put("userdata/Thumbnails/0/a.jpg", b"jpeg")
    for addon in ("plugin.video.umbrella", "plugin.video.alivegr", "skin.confluence", "inputstream.adaptive",
                  "plugin.video.gone"):
        put("userdata/addon_data/%s/settings.xml" % addon, b'<settings version="2" />\n')
    put("userdata/addon_data/plugin.video.seren/settings.xml", seren_xml(trakt_auth="T"))
    put("userdata/addon_data/plugin.program.vagval/keep.txt", b"wizard data\n")

    _put(temp, "cache.tmp", b"cached")
    _put(temp, "kodi.log", b"log line\n")
    return str(home), str(temp)


# ---- a valid backup package, as the validator and staging tests need it ------------------------------


def read(path) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def fx(name) -> bytes:
    """tests/fixtures/addon_xml/<name>.xml"""
    return read(os.path.join(FIXTURES, "addon_xml", name + ".xml"))


def seren_xml(trakt_auth=None, **others) -> bytes:
    """A Seren settings.xml; keyword names stand for setting ids with "_" read as ".", like trakt_auth."""
    settings = dict(others)
    if trakt_auth is not None:
        settings["trakt.auth"] = trakt_auth
    body = "".join('<setting id="%s">%s</setting>' % (k.replace("_", "."), v) for k, v in settings.items())
    return ('<settings version="2">%s</settings>' % body).encode("utf-8")


def fen_db(tmp_path, rows) -> bytes:
    """Bytes of a Fen Light settings DB; rows maps setting_id -> (value, default)."""
    path = str(tmp_path / "fen-settings.db")
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(FEN_SETTINGS_SCHEMA)
        conn.executemany(
            "INSERT INTO settings VALUES (?, 'string', ?, ?)",
            [(sid, default, value) for sid, (value, default) in rows.items()],
        )
        conn.commit()
    return read(path)


def manifest_bytes(**over) -> bytes:
    doc = {
        "schema": 1,
        "kind": "backup",
        "id": "backup",
        "name": "Backup",
        "version": "20260101-120000",
        "kodi": {"min": "21.0.0", "max": "21.89.99"},
        "skin": "skin.estuary",
        "binary_addons": [],
        "enable": ["plugin.video.seren", "repository.vagval", "skin.estuary"],
        "origins": {},
        "settings": {"lookandfeel.skin": "skin.estuary"},
        "repositories": ["repository.vagval"],
    }
    doc.update(over)
    return json.dumps(doc).encode("utf-8")


def good_backup_members(**manifest_over) -> Dict[str, bytes]:
    """The members of a backup zip that passes the validator (id backup, Kodi 21)."""
    return {
        "build.json": manifest_bytes(**manifest_over),
        "addons/plugin.video.seren/addon.xml": fx("plugin.video.seren"),
        "addons/plugin.video.seren/seren.py": b"print('seren')\n",
        "addons/repository.vagval/addon.xml": fx("repository.vagval"),
        "addons/skin.estuary/addon.xml": fx("skin.estuary"),
        SEREN_SETTINGS: seren_xml(**{"general_language": "en"}),
        "userdata/favourites.xml": b"<favourites/>",
        "userdata/keymaps/keyboard.xml": b"<keymap/>",
    }


class FailingFS(LocalFS):
    """A LocalFS that runs out of space: write_bytes raises OSError("No space left on device") on the Nth write.

    With after_path_suffix, only writes made after a write to a path ending with that suffix are counted (that
    write itself is not), so a test can let one step finish and fail the next. A copy goes through write_bytes
    (as the FS base class does it) so it counts too. `writes` is how many writes were counted so far.
    """

    def __init__(self, fail_on_write: int, after_path_suffix: Optional[str] = None):
        self.fail_on_write = fail_on_write
        self.after_path_suffix = after_path_suffix
        self.writes = 0
        self._counting = after_path_suffix is None

    def write_bytes(self, p, data):
        if self._counting:
            self.writes += 1
            if self.writes == self.fail_on_write:
                raise OSError("No space left on device")
        super().write_bytes(p, data)
        if not self._counting and p.replace("\\", "/").endswith(self.after_path_suffix):
            self._counting = True

    def copy(self, src, dst):
        self.write_bytes(dst, self.read_bytes(src))


class LockingFS(LocalFS):
    """A LocalFS where the files named in `locked` (base names) cannot be removed, the way Windows holds open databases
    and loaded DLLs: delete returns False for them, and rmtree leaves them and the folders holding them in place and
    reports them.
    """

    def __init__(self, locked):
        self.locked = set(locked)

    def _held(self, p):
        return os.path.basename(p) in self.locked and os.path.lexists(p)

    def delete(self, p):
        return False if self._held(p) else super().delete(p)

    def rmtree(self, p):
        if os.path.islink(p) or not os.path.isdir(p):
            return [p] if self._held(p) else super().rmtree(p)
        stuck = []
        for name in sorted(os.listdir(p)):
            stuck.extend(self.rmtree(os.path.join(p, name)))
        return stuck or super().rmtree(p)


class FakeUI(InstallUI):
    """Records progress. cancel_at: cancelled() turns True once that stage has been reported."""

    def __init__(self, cancel_at=None):
        self.cancel_at = cancel_at
        self.seen = []

    def progress(self, stage, percent):
        self.seen.append((stage, percent))

    def cancelled(self):
        return self.cancel_at is not None and any(stage == self.cancel_at for stage, _ in self.seen)

    def stages(self):
        return list(dict.fromkeys(stage for stage, _ in self.seen))


class Clock:
    """now(): local time as "YYYY-mm-dd HH:MM:SS", one second later on every call."""

    def __init__(self, start=datetime(2026, 10, 20, 10, 0, 0)):
        self.t = start

    def __call__(self):
        text = self.t.strftime("%Y-%m-%d %H:%M:%S")
        self.t += timedelta(seconds=1)
        return text


def preset_dict(**over) -> dict:
    """One valid preset (Kodi 21) as presets.json holds it; keyword arguments replace top-level keys."""
    doc = {
        "id": "confluence-gr", "name": "Confluence GR", "description": "Confluence, Greek subtitles, Umbrella",
        "version": "1.0.0", "kodi": {"min": "21.0.0", "max": "21.89.99"},
        "addons": [
            {"id": "plugin.video.alivegr", "category": "live", "name": "AliveGR", "replaces": ["plugin.video.AliveGR"]},
            {"id": "plugin.video.umbrella", "category": "movies", "name": "Umbrella",
             "login_hint": "Open Umbrella \u2192 Settings \u2192 Accounts to sign in to Real-Debrid"},
            {"id": "service.subtitles.greeksubs", "category": "subtitles", "name": "GreekSubs"},
        ],
        "skin": {"id": "skin.confluence", "settings": {"autoscroll": True, "homemenunoradiobutton": False}},
        "language": {"locale.language": "resource.language.el_gr", "locale.country": "Greece"},
        "subtitles": {"subtitles.languages": "Greek,English", "subtitles.fontsize": "44",
                      "subtitles.colorpick": "FFFFF44F", "subtitles.tv": "service.subtitles.greeksubs",
                      "locale.subtitlelanguage": "Greek"},
        "kodi_settings": {"general.addonupdates": "0", "lookandfeel.font": "Arial"},
        "addon_layouts": {"plugin.video.umbrella": {"sources.timeout": "30", "appearance.theme": "1"}},
    }
    doc.update(over)
    return doc


class FakePresetOps(PresetOps):
    """Kodi as a preset run sees it. present: installed addons (exact ids); installable: what InstallAddon can get;
    disabled: installed but disabled; rejected_settings / rejected_addon_settings: Kodi settings and (addon, setting)
    pairs Kodi refuses; abort_after_installs: aborting() turns True once that many installs were made; known: what
    installable_ids answers (the ids Kodi's repositories have; None: Kodi does not say), each call counted in
    known_asked.

    Every call is in `events`, one entry each: "install:<id>", "enable:<id>:<bool>", "refresh",
    "skin:<id>", "set:<setting>", "addon:<addon>:<setting>" and "skinsetting:<setting>". The other lists hold what
    Kodi took (a refused setting is only in `events`).
    """

    def __init__(
        self, platform="osx", present=(), installable=(), disabled=(), skin="skin.estuary", skin_ok=True,
        rejected_settings=(), rejected_addon_settings=(), abort_after_installs=None, known=None,
        known_later=None, abort_in_wait=False,
    ):  # fmt: skip
        self.platform = platform
        self.present = set(present)
        self.installable = set(installable)
        self.disabled = set(disabled)
        self.skin = skin
        self.skin_ok = skin_ok
        self.rejected_settings = set(rejected_settings)
        self.rejected_addon_settings = set(rejected_addon_settings)
        self.abort_after_installs = abort_after_installs
        self.known = known
        self.known_later = known_later  # answers of the 2nd, 3rd... installable_ids call (the last one repeats)
        self.abort_in_wait = abort_in_wait
        self.aborted = False
        self.known_asked = 0
        self.install_calls = []  # type: List[str]
        self.enabled_calls = []  # type: List[Tuple[str, bool]]
        self.refreshed = 0
        self.waits = []  # type: List[float]
        self.kodi_set = []  # type: List[Tuple[str, str]]
        self.skin_set = []  # type: List[str]
        self.skin_settings = []  # type: List[Tuple[str, Union[str, bool]]]
        self.addon_settings = {}  # type: Dict[Tuple[str, str], str]
        self.events = []  # type: List[str]
        self.summaries = []  # type: List[Tuple[str, List[str]]]

    @property
    def summary(self):
        return self.summaries[-1] if self.summaries else None

    def has_addon(self, addon_id):
        return addon_id in self.present

    def install_addon(self, addon_id, timeout_s):
        self.events.append("install:" + addon_id)
        self.install_calls.append(addon_id)
        if addon_id in self.installable:
            self.present.add(addon_id)
            return True
        return addon_id in self.present

    def installable_ids(self):
        self.known_asked += 1
        answer = self.known
        if self.known_later and self.known_asked > 1:
            answer = self.known_later[min(self.known_asked - 2, len(self.known_later) - 1)]
        return None if answer is None else set(answer)

    def is_enabled(self, addon_id):
        return addon_id in self.present and addon_id not in self.disabled

    def set_enabled(self, addon_id, enabled):
        self.events.append("enable:%s:%s" % (addon_id, enabled))
        self.enabled_calls.append((addon_id, enabled))
        if addon_id not in self.present:
            return False
        if enabled:
            self.disabled.discard(addon_id)
        else:
            self.disabled.add(addon_id)
        return True

    def refresh_repos(self):
        self.events.append("refresh")
        self.refreshed += 1

    def current_skin(self):
        return self.skin

    def set_skin(self, skin):
        self.events.append("skin:" + skin)
        self.skin_set.append(skin)
        if self.skin_ok:
            self.skin = skin
        return self.skin == skin

    def ask_restore(self, build_name):
        return False

    def show_summary(self, title, lines):
        self.summaries.append((title, list(lines)))

    def aborting(self):
        return self.aborted or (
            self.abort_after_installs is not None and len(self.install_calls) >= self.abort_after_installs
        )

    def set_kodi_setting(self, setting_id, value):
        self.events.append("set:" + setting_id)
        if setting_id in self.rejected_settings:
            return False
        self.kodi_set.append((setting_id, value))
        return True

    def set_addon_setting(self, addon_id, setting_id, value):
        self.events.append("addon:%s:%s" % (addon_id, setting_id))
        if addon_id not in self.present or (addon_id, setting_id) in self.rejected_addon_settings:
            return False
        self.addon_settings[(addon_id, setting_id)] = value
        return True

    def set_skin_setting(self, setting_id, value):
        self.events.append("skinsetting:" + setting_id)
        self.skin_settings.append((setting_id, value))

    def wait(self, seconds):
        self.waits.append(seconds)
        if self.abort_in_wait and seconds < 10:  # not the repository's settle wait, only the short polls
            self.aborted = True
        return self.aborting()
