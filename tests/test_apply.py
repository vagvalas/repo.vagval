"""apply_install: the step that deletes and replaces the addons and userdata of a Kodi home."""

import dataclasses
import os
import sqlite3
import xml.etree.ElementTree as ET
from contextlib import closing

import pytest
from helpers import FailingFS, LockingFS, good_build_members, make_profile, read, write_zip

from vagval.core.apply import KEEP_FILES, ApplyReport, KeepOptions, apply_install
from vagval.core.fs import LocalFS
from vagval.core.keepmap import collect_logins, load_keepmap
from vagval.core.record import InstallRecord, WizardPaths, read_record
from vagval.core.staging import stage

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))
NOW = "2026-10-20 10:00:00"
KODI = "21.3.0"
BUILD_ADDONS = ["plugin.video.seren", "repository.vagval", "skin.estuary"]
GREEK = "userdata/addon_data/plugin.video.seren/λίστα.json"
WIZARD_DATA = "userdata/addon_data/plugin.program.vagval"
DEVICE_GUISETTINGS = (
    b'<settings version="2">\n'
    b'    <setting id="lookandfeel.skin">skin.confluence</setting>\n'
    b'    <setting id="audiooutput.audiodevice">COREAUDIO:Mac</setting>\n'
    b'    <setting id="videoscreen.resolution">16</setting>\n'
    b"</settings>\n"
)


# ---- helpers ---------------------------------------------------------------------------------------


def at(root, rel):
    return os.path.join(root, *rel.split("/"))


def exists(root, rel):
    return os.path.exists(at(root, rel))


def content(root, rel):
    return read(at(root, rel))


def put(root, rel, data):
    LocalFS().write_bytes(at(root, rel), data)


def add_addon(home, addon_id, xml=None):
    if xml is None:
        xml = ('<addon id="%s" version="1.0.0" name="%s"/>' % (addon_id, addon_id)).encode("utf-8")
    put(home, "addons/%s/addon.xml" % addon_id, xml)
    put(home, "addons/%s/default.py" % addon_id, b"print('hi')\n")


def staged_manifest(home, extra=None, **manifest_over):
    """Stage a valid build (good_build_members, plus extra members) into the wizard's staging folder; its manifest."""
    paths = WizardPaths.from_home(home)
    members = good_build_members(**manifest_over)
    members.update(extra or {})
    os.makedirs(paths.downloads, exist_ok=True)
    zip_path = write_zip(os.path.join(paths.downloads, "build.zip"), members)
    return stage(zip_path, LocalFS(), paths.staging, KM, KODI)


def apply(home, mode="fresh", fs=None, manifest=None, previous=None, saved=None, keep_files=None):
    if manifest is None:
        manifest = staged_manifest(home)
    return apply_install(
        fs or LocalFS(), WizardPaths.from_home(home), manifest, mode, previous, KM, saved or {}, keep_files or {}, NOW
    )


def previous_record(build_id="main", addons=()):
    return InstallRecord(build_id, "Main", "1.0.0", "21.0.0", "21.89.99", list(addons), "2026-01-01 00:00:00")


def settings_of(data):
    return {s.get("id"): s.text or "" for s in ET.fromstring(data).iter("setting")}


def guisettings(home):
    return settings_of(content(home, "userdata/guisettings.xml"))


def seren_setting(home, setting_id):
    return settings_of(content(home, "userdata/addon_data/plugin.video.seren/settings.xml")).get(setting_id)


def db_rows(home):
    """addonID -> (enabled, origin) from the profile's Addons33.db"""
    with closing(sqlite3.connect(at(home, "userdata/Database/Addons33.db"))) as conn:
        return {a: (e, o) for a, e, o in conn.execute("SELECT addonID, enabled, origin FROM installed")}


def snapshot(home):
    return {rel: content(home, rel) for rel in LocalFS().walk_files(home)}


def test_keep_options_and_files():
    assert KeepOptions() == KeepOptions(logins=True, favourites=True, sources=True, advancedsettings=False)
    assert KEEP_FILES == {
        "favourites": "favourites.xml",
        "sources": "sources.xml",
        "advancedsettings": "advancedsettings.xml",
    }


def test_locking_fs_refuses_the_named_files(tmp_path):
    put(str(tmp_path), "a/b/held.db", b"x")
    put(str(tmp_path), "a/free.txt", b"x")
    fs = LockingFS(locked={"held.db"})
    assert fs.delete(at(str(tmp_path), "a/b/held.db")) is False
    assert fs.rmtree(at(str(tmp_path), "a")) == [at(str(tmp_path), "a/b/held.db")]
    assert exists(str(tmp_path), "a/b/held.db") and not exists(str(tmp_path), "a/free.txt")


# ---- fresh and restore: the wipe --------------------------------------------------------------------


def test_fresh_wipes_but_protects(tmp_path):
    home = make_profile(tmp_path / "h")
    add_addon(home, "script.module.certifi")
    add_addon(home, "plugin.video.old")
    rep = apply(home)
    left = os.listdir(os.path.join(home, "addons"))
    assert {"plugin.program.vagval", "script.module.certifi", "repository.vagval", "inputstream.adaptive"} <= set(left)
    assert "plugin.video.old" not in left
    assert exists(home, "userdata/Database/Addons33.db") and not exists(home, "userdata/Thumbnails")
    assert rep.db_written


def test_fresh_leaves_only_the_build_and_what_the_device_keeps(tmp_path):
    home = make_profile(tmp_path / "h")
    add_addon(home, "plugin.video.old")
    rep = apply(home)
    assert set(os.listdir(at(home, "addons"))) == {
        "plugin.program.vagval",
        "repository.vagval",
        "inputstream.adaptive",
        "plugin.video.seren",
        "skin.estuary",
    }
    assert content(home, "addons/inputstream.adaptive/inputstream.adaptive.dll") == b"MZ native"
    userdata = {"addon_data", "Database", "guisettings.xml", "favourites.xml", "keymaps"}
    assert set(os.listdir(at(home, "userdata"))) == userdata
    assert os.listdir(at(home, "userdata/Database")) == ["Addons33.db"]
    assert set(os.listdir(at(home, "userdata/addon_data"))) == {"plugin.program.vagval", "plugin.video.seren"}
    assert os.listdir(at(home, "userdata/addon_data/plugin.video.seren")) == ["settings.xml"]
    assert exists(home, "kodi.log")  # outside addons/ and userdata/: never touched
    assert rep == ApplyReport(locked=[], removed_addons=[], pending_logins={}, db_written=True)


def test_fresh_keeps_device_files_and_the_wizard_data(tmp_path):
    home = make_profile(tmp_path / "h")
    kept = {
        "userdata/profiles.xml": b"<profiles/>",
        "userdata/peripheral_data/USB_045E_028E.xml": b"<peripheral/>",
        "userdata/Database/Addons27.db": b"older Kodi",
        "userdata/Database/Addons27.db-journal": b"its journal",
        WIZARD_DATA + "/backups/auto-20261020-100000.zip": b"PK backup",
        WIZARD_DATA + "/keep/logins.json": b"{}",
    }
    for rel, data in kept.items():
        put(home, rel, data)
    apply(home)
    assert {rel: content(home, rel) for rel in kept} == kept


def test_restore_wipes_like_fresh_but_restores_no_keep_data(tmp_path):
    home = make_profile(tmp_path / "h")
    add_addon(home, "plugin.video.old")
    saved = collect_logins(LocalFS(), home, KM)
    rep = apply(home, "restore", saved=saved, keep_files={"favourites": b"<favourites>mine</favourites>"})
    assert not exists(home, "addons/plugin.video.old") and exists(home, "addons/inputstream.adaptive")
    assert not exists(home, "userdata/Thumbnails") and exists(home, "userdata/Database/Addons33.db")
    assert content(home, "userdata/favourites.xml") == b"<favourites/>"  # the package's own
    assert seren_setting(home, "trakt.auth") is None
    assert rep.pending_logins == {} and rep.removed_addons == [] and rep.db_written


BROKEN_ADDON_XML = {
    "plugin.video.badxml": b"<addon id=",
    "plugin.video.badencoding": b'<?xml version="1.0" encoding="bogus"?><addon id="x"/>',
    "plugin.video.notanaddon": b"<settings/>",
}


def test_only_an_addon_folder_without_addon_xml_is_removed(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, "addons/plugin.video.noxml/default.py", b"x")
    for addon, xml in BROKEN_ADDON_XML.items():
        add_addon(home, addon, xml=xml)
    add_addon(home, "script.module.certifi", xml=b"<addon id=")  # protected by its name
    rep = apply(home)
    assert not exists(home, "addons/plugin.video.noxml")
    for addon, xml in BROKEN_ADDON_XML.items():  # an addon.xml that is there but unusable: kept and reported
        assert content(home, "addons/%s/addon.xml" % addon) == xml and exists(home, "addons/%s/default.py" % addon)
    assert sorted(rep.locked) == sorted(at(home, "addons/" + addon) for addon in BROKEN_ADDON_XML)
    assert exists(home, "addons/script.module.certifi/addon.xml")


@pytest.mark.parametrize("native", ["inputstream.ffmpegdirect.so.21", "inputstream.ffmpegdirect.dll"])
def test_binary_addon_with_a_corrupt_addon_xml_survives_a_fresh_wipe(tmp_path, native):
    home = make_profile(tmp_path / "h")
    put(home, "addons/inputstream.ffmpegdirect/addon.xml", b'<addon id="inputstream.ffmpegdirect" library_linux="inp')
    put(home, "addons/inputstream.ffmpegdirect/" + native, b"native code")
    rep = apply(home)
    assert content(home, "addons/inputstream.ffmpegdirect/" + native) == b"native code"
    assert exists(home, "addons/inputstream.ffmpegdirect/addon.xml")
    assert rep.locked == [at(home, "addons/inputstream.ffmpegdirect")]


def test_update_keeps_a_dropped_addon_whose_addon_xml_is_corrupt(tmp_path):
    home = make_profile(tmp_path / "h")
    add_addon(home, "plugin.video.fenlight", xml=b"<addon id=")
    rep = apply(home, "update", previous=previous_record(addons=["plugin.video.fenlight"]))
    assert rep.removed_addons == [] and rep.locked == [at(home, "addons/plugin.video.fenlight")]
    assert exists(home, "addons/plugin.video.fenlight/default.py")


@pytest.mark.parametrize("mode", ["fresh", "restore"])
def test_wipe_keeps_the_other_profiles(tmp_path, mode):
    home = make_profile(tmp_path / "h")
    kept = {
        "userdata/profiles.xml": b"<profiles/>",
        "userdata/profiles/kid/guisettings.xml": b"<settings/>",
        "userdata/profiles/kid/Database/MyVideos131.db": b"kid library",
        "userdata/profiles/kid/addon_data/plugin.video.seren/settings.xml": b"<settings/>",
    }
    for rel, data in kept.items():
        put(home, rel, data)
    apply(home, mode)
    assert {rel: content(home, rel) for rel in kept} == kept


def test_broken_addon_that_cannot_be_removed_is_reported(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, "addons/plugin.video.noxml/stuck.bin", b"held")
    put(home, "addons/plugin.video.noxml/default.py", b"x")
    rep = apply(home, fs=LockingFS(locked={"stuck.bin"}))
    assert rep.locked == [at(home, "addons/plugin.video.noxml/stuck.bin")]
    assert os.listdir(at(home, "addons/plugin.video.noxml")) == ["stuck.bin"]


def test_an_addon_xml_that_cannot_be_read_keeps_its_addon(tmp_path):
    class UnreadableFS(LocalFS):
        def read_bytes(self, p):
            if p == at(home, "addons/plugin.video.held/addon.xml"):
                raise OSError("I/O error")
            return super().read_bytes(p)

    home = make_profile(tmp_path / "h")
    add_addon(home, "plugin.video.held")
    rep = apply(home, fs=UnreadableFS())
    assert exists(home, "addons/plugin.video.held/addon.xml") and exists(home, "addons/plugin.video.held/default.py")
    assert rep.locked == [at(home, "addons/plugin.video.held")]


def test_binary_addon_found_by_its_native_files_is_kept(tmp_path):
    home = make_profile(tmp_path / "h")
    add_addon(home, "vfs.rar")
    put(home, "addons/vfs.rar/lib/vfs.rar.so.21", b"ELF")
    apply(home)
    assert exists(home, "addons/vfs.rar/lib/vfs.rar.so.21") and exists(home, "addons/vfs.rar/default.py")


def test_locked_file_is_reported_not_fatal(tmp_path):
    home = make_profile(tmp_path / "h")
    rep = apply(home, fs=LockingFS(locked={"RssFeeds.xml"}))
    assert rep.locked == [at(home, "userdata/RssFeeds.xml")]
    assert content(home, "userdata/RssFeeds.xml") == b"<rssfeeds />\n"
    assert not exists(home, "userdata/Database/Textures13.db") and exists(home, "addons/skin.estuary/addon.xml")
    assert rep.db_written and read_record(LocalFS(), WizardPaths.from_home(home)).build_id == "main"


# The databases Kodi keeps open on Windows, with the sidecars SQLite leaves next to them.
KODI_DATABASES = (
    "MyVideos131.db", "MyVideos131.db-wal", "MyVideos131.db-shm", "MyMusic83.db", "MyMusic83.db-journal",
    "Textures13.db", "ViewModes6.db", "TV46.db", "Epg16.db",
)  # fmt: skip


class NoTruncateFS(LockingFS):
    """A LockingFS whose locked files cannot be written either (not even emptied)."""

    def write_bytes(self, p, data):
        if self._held(p):
            raise PermissionError(13, "The process cannot access the file", p)
        super().write_bytes(p, data)


@pytest.mark.parametrize("mode", ["fresh", "restore"])
def test_databases_kodi_holds_open_are_emptied_in_place(tmp_path, mode):
    home = make_profile(tmp_path / "h")
    for name in KODI_DATABASES:
        put(home, "userdata/Database/" + name, b"old library data of " + name.encode("ascii"))
    rep = apply(home, mode, fs=LockingFS(locked=set(KODI_DATABASES)))
    assert {name: len(content(home, "userdata/Database/" + name)) for name in KODI_DATABASES} == {
        name: 0 for name in KODI_DATABASES
    }
    assert rep.locked == []
    assert sorted(rep.emptied) == sorted(at(home, "userdata/Database/" + name) for name in KODI_DATABASES)
    assert rep.db_written and db_rows(home)["skin.estuary"] == (1, "repository.xbmc.org")  # Addons33.db as it was


def test_a_database_that_cannot_be_emptied_either_is_reported(tmp_path):
    home = make_profile(tmp_path / "h")
    rep = apply(home, fs=NoTruncateFS(locked={"MyVideos131.db"}))
    assert rep.locked == [at(home, "userdata/Database/MyVideos131.db")] and rep.emptied == []
    assert content(home, "userdata/Database/MyVideos131.db") == b"my video library"


def test_only_databases_are_emptied_in_place(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, "userdata/Database/MyVideos131.db.bak", b"an old copy")
    rep = apply(home, fs=LockingFS(locked={"MyVideos131.db.bak", "MyVideos131.db"}))
    assert rep.locked == [at(home, "userdata/Database/MyVideos131.db.bak")]
    assert content(home, "userdata/Database/MyVideos131.db.bak") == b"an old copy"
    assert rep.emptied == [at(home, "userdata/Database/MyVideos131.db")]


def test_update_never_empties_a_database(tmp_path):
    home = make_profile(tmp_path / "h")
    rep = apply(home, "update", fs=LockingFS(locked=set(KODI_DATABASES)))
    assert content(home, "userdata/Database/MyVideos131.db") == b"my video library" and rep.emptied == []


# ---- update ----------------------------------------------------------------------------------------


def test_update_removes_only_dropped_build_addons(tmp_path):
    home = make_profile(tmp_path / "h")
    add_addon(home, "plugin.video.fenlight")
    add_addon(home, "plugin.video.mine")
    prev = previous_record(addons=["plugin.video.seren", "plugin.video.fenlight"])
    rep = apply(home, "update", previous=prev)
    assert rep.removed_addons == ["plugin.video.fenlight"] and exists(home, "addons/plugin.video.mine")
    assert not exists(home, "addons/plugin.video.fenlight") and exists(home, "addons/plugin.video.seren/seren.py")


def test_update_keeps_the_users_data(tmp_path):
    home = make_profile(tmp_path / "h")
    before = snapshot(home)
    apply(home, "update", previous=previous_record(addons=BUILD_ADDONS))
    after = snapshot(home)
    written = set(good_build_members()) | {"userdata/guisettings.xml", "userdata/Database/Addons33.db"}
    untouched = [r for r in before if r not in written and not r.startswith(WIZARD_DATA + "/")]
    assert "userdata/Thumbnails/0/a.jpg" in untouched and "userdata/Database/MyVideos131.db" in untouched
    assert {r: after.get(r) for r in untouched} == {r: before[r] for r in untouched}


@pytest.mark.parametrize("prev", [None, previous_record(build_id="other", addons=["plugin.video.mine"])])
def test_update_from_no_or_another_build_removes_nothing(tmp_path, prev):
    home = make_profile(tmp_path / "h")
    add_addon(home, "plugin.video.mine")
    assert apply(home, "update", previous=prev).removed_addons == []
    assert exists(home, "addons/plugin.video.mine")


def test_update_never_removes_protected_or_binary_addons(tmp_path):
    home = make_profile(tmp_path / "h")
    add_addon(home, "script.module.certifi")
    prev = previous_record(addons=["script.module.certifi", "plugin.program.vagval", "inputstream.adaptive"])
    rep = apply(home, "update", previous=prev)
    assert rep.removed_addons == [] and rep.locked == []
    for addon in ("script.module.certifi", "plugin.program.vagval", "inputstream.adaptive"):
        assert exists(home, "addons/%s/addon.xml" % addon)


def test_update_ignores_ids_that_are_not_a_plain_folder_name(tmp_path):
    home = make_profile(tmp_path / "h")
    victim = str(tmp_path / "victim")  # an absolute id; every id here resolves inside tmp_path if it were used
    put(victim, "f.txt", b"x")
    ids = ["..", "../userdata", ".", "", "plugin.video.seren/../../userdata", "a\\..\\..", victim]
    prev = previous_record(addons=ids)
    rep = apply(home, "update", previous=prev)
    assert rep.removed_addons == [] and rep.locked == []
    assert exists(home, "userdata/guisettings.xml") and exists(home, "addons/skin.estuary") and exists(victim, "f.txt")


def test_dropped_addon_that_cannot_be_removed_is_reported(tmp_path):
    home = make_profile(tmp_path / "h")
    add_addon(home, "plugin.video.fenlight")
    put(home, "addons/plugin.video.fenlight/held.bin", b"x")
    prev = previous_record(addons=["plugin.video.fenlight"])
    rep = apply(home, "update", fs=LockingFS(locked={"held.bin"}), previous=prev)
    assert rep.removed_addons == [] and rep.locked == [at(home, "addons/plugin.video.fenlight/held.bin")]


def test_update_build_files_win_and_logins_come_back(tmp_path):
    home = make_profile(tmp_path / "h")
    saved = collect_logins(LocalFS(), home, KM)
    rep = apply(home, "update", previous=previous_record(addons=BUILD_ADDONS), saved=saved)
    assert seren_setting(home, "general.language") == "en" and seren_setting(home, "trakt.auth") == "T"
    assert seren_setting(home, "general.playstyle") is None  # the build's settings.xml replaced the device's
    assert rep.pending_logins == {}  # Fen Light's database is still there, so its login went straight back


# ---- copy, settings, keep data ---------------------------------------------------------------------


def test_fresh_keeps_device_audio_and_applies_overlay(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, "userdata/guisettings.xml", DEVICE_GUISETTINGS)
    overlay = {"lookandfeel.skin": "skin.estuary", "locale.country": "Greece"}
    apply(home, manifest=staged_manifest(home, settings=overlay))
    out = guisettings(home)
    assert out["audiooutput.audiodevice"] == "COREAUDIO:Mac" and out["lookandfeel.skin"] == "skin.estuary"
    assert out["videoscreen.resolution"] == "16" and out["locale.country"] == "Greece"


@pytest.mark.parametrize(
    "corrupt",
    [b"<settings><setting id=", b'<?xml version="1.0" encoding="bogus"?><settings/>', b"<addon/>"],
)
def test_corrupt_guisettings_is_set_aside_and_replaced(tmp_path, corrupt):
    home = make_profile(tmp_path / "h")
    put(home, "userdata/guisettings.xml", corrupt)
    apply(home)
    assert content(home, "userdata/guisettings.xml.vagval-broken") == corrupt
    assert guisettings(home) == {"lookandfeel.skin": "skin.estuary"}


def test_missing_guisettings_gets_the_overlay(tmp_path):
    home = make_profile(tmp_path / "h")
    os.remove(at(home, "userdata/guisettings.xml"))
    apply(home)
    assert guisettings(home) == {"lookandfeel.skin": "skin.estuary"}
    assert not exists(home, "userdata/guisettings.xml.vagval-broken")


def test_keep_files_and_logins_survive(tmp_path):
    home = make_profile(tmp_path / "h")
    saved = collect_logins(LocalFS(), home, KM)
    fav = content(home, "userdata/favourites.xml")
    rep = apply(home, saved=saved, keep_files={"favourites": fav, "sources": b"<sources>mine</sources>"})
    assert content(home, "userdata/favourites.xml") == fav and seren_setting(home, "trakt.auth") == "T"
    assert content(home, "userdata/sources.xml") == b"<sources>mine</sources>"
    assert seren_setting(home, "general.language") == "en"  # the build's settings stay next to the login
    # Fen Light's settings database went with the wipe: its login waits for first start
    assert rep.pending_logins == {"plugin.video.fenlight": {"rd.token": "abc"}}


def test_keep_files_only_writes_the_files_it_knows(tmp_path):
    home = make_profile(tmp_path / "h")
    apply(home, keep_files={"advancedsettings": b"<advancedsettings/>", "../../evil": b"x", "passwords": b"x"})
    assert content(home, "userdata/advancedsettings.xml") == b"<advancedsettings/>"
    assert not exists(str(tmp_path), "evil") and not exists(home, "evil")
    assert not exists(home, "userdata/passwords") and not exists(home, "userdata/passwords.xml")


def test_greek_names_survive(tmp_path):
    home = make_profile(tmp_path / "Βαγγέλης")
    data = '{"λίστα": ["ταινίες"]}'.encode("utf-8")
    extra = {GREEK: data, "addons/plugin.video.seren/resources/ελληνικά.txt": "κείμενο".encode("utf-8")}
    apply(home, manifest=staged_manifest(home, extra=extra))
    assert exists(home, GREEK) and content(home, GREEK) == data
    assert content(home, "addons/plugin.video.seren/resources/ελληνικά.txt") == "κείμενο".encode("utf-8")


def test_copy_skips_build_json_the_wizard_and_the_addons_db(tmp_path):
    home = make_profile(tmp_path / "h")
    manifest = staged_manifest(home)
    staging = WizardPaths.from_home(home).staging
    wizard_xml = content(home, "addons/plugin.program.vagval/addon.xml")
    put(staging, "addons/plugin.program.vagval/addon.xml", b'<addon id="plugin.program.vagval" version="9.0.0"/>')
    put(staging, WIZARD_DATA + "/pending.json", b"{}")
    put(staging, "userdata/Database/Addons33.db", b"not a database")
    rep = apply(home, manifest=manifest)
    assert content(home, "addons/plugin.program.vagval/addon.xml") == wizard_xml
    assert not exists(home, WIZARD_DATA + "/pending.json") and not exists(home, "build.json")
    assert rep.db_written and db_rows(home)["skin.estuary"] == (1, "repository.xbmc.org")


# ---- Addons DB and the record ----------------------------------------------------------------------


def test_addons_db_enables_the_build_with_its_origins(tmp_path):
    home = make_profile(tmp_path / "h")
    with closing(sqlite3.connect(at(home, "userdata/Database/Addons33.db"))) as conn:
        conn.execute("UPDATE installed SET enabled = 0, disabledReason = 1 WHERE addonID = 'plugin.video.seren'")
        conn.commit()
    rep = apply(home, manifest=staged_manifest(home, origins={"repository.vagval": "repository.vagval"}))
    rows = db_rows(home)
    assert rep.db_written and rows["plugin.video.seren"] == (1, "repository.vagval")
    assert rows["repository.vagval"] == (1, "repository.vagval") and rows["skin.estuary"] == (1, "repository.xbmc.org")


def test_without_an_addons_db_nothing_is_written(tmp_path):
    home = make_profile(tmp_path / "h")
    os.remove(at(home, "userdata/Database/Addons33.db"))
    rep = apply(home)
    assert not rep.db_written and os.listdir(at(home, "userdata/Database")) == []
    assert read_record(LocalFS(), WizardPaths.from_home(home)) is not None


def test_an_unusable_addons_db_is_not_fatal(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, "userdata/Database/Addons33.db", b"not a database, only some bytes" * 8)
    rep = apply(home)
    assert not rep.db_written and read_record(LocalFS(), WizardPaths.from_home(home)) is not None


def test_record_is_written_incomplete(tmp_path):
    home = make_profile(tmp_path / "h")
    apply(home)
    assert read_record(LocalFS(), WizardPaths.from_home(home)) == InstallRecord(
        build_id="main",
        name="Main",
        version="2.0.0",
        kodi_min="21.0.0",
        kodi_max="21.89.99",
        addons=BUILD_ADDONS,
        installed_at=NOW,
        complete=False,
        failed_binaries=[],
    )


# ---- refusing to start -----------------------------------------------------------------------------


def test_nothing_staged_changes_nothing(tmp_path):
    home = make_profile(tmp_path / "h")
    manifest = staged_manifest(home)
    LocalFS().rmtree(WizardPaths.from_home(home).staging)
    before = snapshot(home)
    with pytest.raises(ValueError):
        apply(home, manifest=manifest)
    assert snapshot(home) == before


def test_a_staged_package_that_is_not_the_manifest_changes_nothing(tmp_path):
    home = make_profile(tmp_path / "h")
    manifest = staged_manifest(home)
    before = snapshot(home)
    with pytest.raises(ValueError):
        apply(home, manifest=dataclasses.replace(manifest, version="9.9.9"))
    assert snapshot(home) == before


def test_unknown_mode_changes_nothing(tmp_path):
    home = make_profile(tmp_path / "h")
    manifest = staged_manifest(home)
    before = snapshot(home)
    with pytest.raises(ValueError):
        apply(home, "wipe", manifest=manifest)
    assert snapshot(home) == before


def test_a_failed_write_is_raised_for_the_installer_to_roll_back(tmp_path):
    home = make_profile(tmp_path / "h")
    manifest = staged_manifest(home)
    with pytest.raises(OSError, match="No space left on device"):
        apply(home, fs=FailingFS(fail_on_write=3), manifest=manifest)
