import hashlib
import os
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from contextlib import closing
from typing import Dict, List

import pytest
from helpers import ADDONS_DB_SCHEMA, make_profile

from vagval.core import package
from vagval.core.fs import FS, LocalFS
from vagval.core.keepmap import load_keepmap
from vagval.core.manifest import load_manifest
from vagval.core.package import (
    PackageError,
    PackageMeta,
    build_package,
    estimate_size,
    plan_files,
)
from vagval.core.validate import validate_package

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))
KODI_21 = dict(kodi_min="21.0.0", kodi_max="21.89.99")
META_BACKUP = PackageMeta(kind="backup", id="backup", version="1", **KODI_21)

SEREN_XML = "userdata/addon_data/plugin.video.seren/settings.xml"
FEN_DB = "userdata/addon_data/plugin.video.fenlight/databases/settings.db"


def zip_names(zip_path):
    with zipfile.ZipFile(zip_path) as zf:
        return zf.namelist()


def zip_read(zip_path, name):
    with zipfile.ZipFile(zip_path) as zf:
        return zf.read(name)


def sha256_of(path):
    return hashlib.sha256(read(path)).hexdigest()


def seren_trakt_auth(zip_path):
    for setting in ET.fromstring(zip_read(zip_path, SEREN_XML)).iter("setting"):
        if setting.get("id") == "trakt.auth":
            return setting.text
    return None


def put(home, rel, data):
    path = os.path.join(home, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def snapshot(home) -> Dict[str, bytes]:
    found = {}
    for folder, _dirs, files in os.walk(home):
        for name in files:
            path = os.path.join(folder, name)
            found[os.path.relpath(path, home)] = read(path)
    return found


def db_from_zip(tmp_path, zip_path, member):
    """Extract a database member to a real file and return its path."""
    path = str(tmp_path / "extracted.db")
    with open(path, "wb") as fh:
        fh.write(zip_read(zip_path, member))
    return path


def fen_values(db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        return dict(conn.execute("SELECT setting_id, setting_value FROM settings").fetchall())


class MemFS(FS):
    """A read-only FS over a dict of full path -> bytes, standing in for xbmcvfs: no os calls reach the profile."""

    def __init__(self, files):
        self.files = files
        self.reads = []  # type: List[str]

    def isdir(self, p):
        prefix = p.rstrip("/") + "/"
        return any(f.startswith(prefix) for f in self.files)

    def exists(self, p):
        return p in self.files or self.isdir(p)

    def listdir(self, p):
        prefix = p.rstrip("/") + "/"
        dirs, files = set(), set()
        for path in self.files:
            if path.startswith(prefix):
                head, _, tail = path[len(prefix):].partition("/")
                (dirs if tail else files).add(head)
        return sorted(dirs), sorted(files)

    def read_bytes(self, p):
        if p not in self.files:
            raise OSError("no such file: %s" % p)
        self.reads.append(p)
        return self.files[p]

    def size(self, p):
        return len(self.files.get(p, b""))

    def write_bytes(self, p, data):
        raise AssertionError("the packager must not write to the profile")

    def delete(self, p):
        raise AssertionError("the packager must not delete from the profile")

    def rmtree(self, p):
        raise AssertionError("the packager must not delete from the profile")

    def makedirs(self, p):
        raise AssertionError("the packager must not write to the profile")


# ---- the brief's tests -----------------------------------------------------------------------------


def test_backup_from_profile(tmp_path):
    home = make_profile(tmp_path / "home")
    rep = build_package(LocalFS(), home, str(tmp_path / "b.zip"), META_BACKUP, KM)
    names = zip_names(rep.zip_path)
    assert rep.manifest.binary_addons == ["inputstream.adaptive"]
    assert rep.manifest.enable == ["plugin.video.seren", "repository.vagval", "skin.estuary"]
    assert rep.manifest.repositories == ["repository.vagval"]
    assert rep.manifest.origins == {"plugin.video.seren": "repository.vagval", "skin.estuary": "repository.xbmc.org"}
    assert rep.manifest.settings == {
        "lookandfeel.skin": "skin.estuary",
        "locale.country": "Australia (24h)",
        "subtitles.languages": "English,Greek",
    }
    assert "userdata/addon_data/plugin.video.seren/λίστα.json" in names
    for bad in (
        "userdata/Database/Addons33.db",
        "addons/plugin.program.vagval/addon.xml",
        "userdata/addon_data/plugin.video.fenlight/databases/maincache.db",
        "kodi.log",
    ):
        assert bad not in names
    assert validate_package(rep.zip_path)[1] == []
    assert rep.sha256 == sha256_of(rep.zip_path) and rep.size == os.path.getsize(rep.zip_path)


def test_backup_keeps_library_and_logins(tmp_path):
    rep = build_package(LocalFS(), make_profile(tmp_path / "h"), str(tmp_path / "k.zip"), META_BACKUP, KM)
    names = zip_names(rep.zip_path)
    assert "userdata/Database/MyVideos131.db" in names and "userdata/Database/Textures13.db" not in names
    assert seren_trakt_auth(rep.zip_path) == "T"


@pytest.mark.parametrize("kind", ["backup"])
def test_estimate_matches_planned_files(tmp_path, kind):
    home = make_profile(tmp_path / "h")
    planned = plan_files(LocalFS(), home, kind, KM)[0]
    assert estimate_size(LocalFS(), home, kind, KM) == sum(os.path.getsize(s) for s, _ in planned) > 0


# ---- planning --------------------------------------------------------------------------------------


def test_plan_is_sorted_posix_pairs_and_lists_binary_addons(tmp_path):
    home = make_profile(tmp_path / "h")
    for kind in ("backup",):
        files, binaries = plan_files(LocalFS(), home, kind, KM)
        arcnames = [arc for _src, arc in files]
        assert arcnames == sorted(arcnames) and "\\" not in "".join(arcnames)
        assert all(os.path.isfile(src) for src, _arc in files)
        assert binaries == ["inputstream.adaptive"]
        assert "addons/inputstream.adaptive/addon.xml" not in arcnames


def test_a_backup_skips_binaries_caches_the_wizard_and_the_rest_of_the_home(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, "addons/temp/x.txt", "temp")
    put(home, "addons/loose-file.txt", "not an addon")
    put(home, "addons/plugin.video.seren/seren.log", "log")
    put(home, "userdata/addon_data/plugin.video.seren/seren.log", "log")
    put(home, "userdata/Thumbnails/Video/b.jpg", "jpeg")
    put(home, "temp/kodi.log", "log")
    put(home, "cache/y.bin", "cache")
    put(home, "kodi.old.log", "log")
    for kind in ("backup",):
        arcnames = [arc for _src, arc in plan_files(LocalFS(), home, kind, KM)[0]]
        assert [a for a in arcnames if a.startswith(("addons/packages", "addons/temp"))] == []
        assert [a for a in arcnames if "plugin.program.vagval" in a] == []
        assert [a for a in arcnames if a.startswith(("userdata/Thumbnails", "temp", "cache"))] == []
        assert [a for a in arcnames if a.endswith(".log") or a.endswith(".dll")] == []
        assert "addons/loose-file.txt" not in arcnames
        assert "addons/plugin.video.seren/seren.py" in arcnames


@pytest.mark.parametrize("meta", [META_BACKUP], ids=["backup"])
def test_compiled_python_is_never_packaged(tmp_path, meta):
    home = make_profile(tmp_path / "h")
    for rel in (
        "addons/plugin.video.seren/__pycache__/seren.cpython-311.pyc",
        "addons/plugin.video.seren/resources/lib/__pycache__/x.cpython-38.pyc",
        "addons/plugin.video.seren/resources/lib/__pycache__/notes.txt",
        "addons/plugin.video.seren/resources/lib/old.pyc",
        "addons/plugin.video.seren/resources/lib/old.PYO",
        "userdata/addon_data/plugin.video.seren/__pycache__/x.cpython-311.pyc",
    ):
        put(home, rel, "bytecode")
    rep = build_package(LocalFS(), home, str(tmp_path / "p.zip"), meta, KM)
    names = zip_names(rep.zip_path)
    assert [n for n in names if "__pycache__" in n or n.lower().endswith((".pyc", ".pyo"))] == []
    assert "addons/plugin.video.seren/seren.py" in names and rep.skipped == []  # left out quietly, like a log
    assert validate_package(rep.zip_path)[1] == []


def test_backup_keeps_userdata_except_thumbnails_caches_rebuilt_dbs_and_the_wizards_own_data(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, "userdata/profiles.xml", "<profiles />")
    put(home, "userdata/peripheral_data/x.xml", "<peripheral />")
    arcnames = [arc for _src, arc in plan_files(LocalFS(), home, "backup", KM)[0] if arc.startswith("userdata/")]
    assert arcnames == [
        "userdata/Database/MyVideos131.db",
        "userdata/RssFeeds.xml",
        "userdata/addon_data/plugin.video.fenlight/databases/settings.db",
        "userdata/addon_data/plugin.video.seren/settings.xml",
        "userdata/addon_data/plugin.video.seren/λίστα.json",
        "userdata/addon_data/skin.estuary/settings.xml",
        "userdata/favourites.xml",
        "userdata/guisettings.xml",
        "userdata/peripheral_data/x.xml",
        "userdata/profiles.xml",
        "userdata/sources.xml",
    ]


def test_a_backup_leaves_addon_caches_out_but_keeps_settings_databases(tmp_path):
    home = make_profile(tmp_path / "h")  # its seren/cache.db and fenlight/databases/maincache.db are caches
    put(home, FEN_DB + "-wal", "changes not yet in settings.db")
    put(home, "userdata/addon_data/plugin.video.seren/torrents.sqlite", "the addon's own data")
    put(home, "userdata/addon_data/plugin.video.seren/cache.db-wal", "cache changes")
    put(home, "userdata/addon_data/plugin.video.fenlight/databases/maincache.db-journal", "cache journal")
    put(home, "userdata/addon_data/plugin.video.seren/TorrentCache.sqlite", "a cache, whatever the case")
    rep = build_package(LocalFS(), home, str(tmp_path / "k.zip"), META_BACKUP, KM)
    names = zip_names(rep.zip_path)
    assert [n for n in names if n.startswith("userdata/addon_data/") and (".db" in n or ".sqlite" in n)] == [
        FEN_DB, FEN_DB + "-wal", "userdata/addon_data/plugin.video.seren/torrents.sqlite",
    ]  # fmt: skip
    assert "userdata/Database/MyVideos131.db" in names  # Kodi's own library is the user's, not a cache
    assert validate_package(rep.zip_path)[1] == []


FEN_DATA = "userdata/addon_data/plugin.video.fenlight/databases/"


def test_a_backup_leaves_a_cache_sqlite_and_its_sidecars_out_but_keeps_other_sqlite_and_its_wal(tmp_path):
    home = make_profile(tmp_path / "h")
    base = "userdata/addon_data/plugin.video.seren/"
    for name in ("fooCache.sqlite", "fooCache.sqlite-wal", "fooCache.sqlite-shm", "foo.sqlite", "foo.sqlite-wal"):
        put(home, base + name, name)
    rep = build_package(LocalFS(), home, str(tmp_path / "k.zip"), META_BACKUP, KM)
    assert [n[len(base):] for n in zip_names(rep.zip_path) if n.startswith(base) and "sqlite" in n] == [
        "foo.sqlite", "foo.sqlite-wal",
    ]  # fmt: skip


def test_a_backup_keeps_every_addon_database_but_the_caches(tmp_path):
    """An addon's own data (Fen Light's watched list, favourites, menus) is the user's: a backup holds it, with the
    -wal/-shm SQLite keeps beside it; only a database whose name says cache stays out."""
    home = make_profile(tmp_path / "h")
    for name in ("watched.db", "favourites.db", "navigator.db"):
        put(home, FEN_DATA + name, "fen light's own " + name)
    put(home, FEN_DATA + "watched.db-wal", "changes not yet in watched.db")
    put(home, FEN_DATA + "watched.db-shm", "shared memory of watched.db")
    put(home, FEN_DATA + "maincache.db-shm", "cache")
    rep = build_package(LocalFS(), home, str(tmp_path / "k.zip"), META_BACKUP, KM)
    assert [n[len(FEN_DATA):] for n in zip_names(rep.zip_path) if n.startswith(FEN_DATA)] == [
        "favourites.db", "navigator.db", "settings.db", "watched.db", "watched.db-shm", "watched.db-wal",
    ]  # fmt: skip
    planned = plan_files(LocalFS(), home, "backup", KM)[0]
    assert FEN_DATA + "watched.db" in [member for _source, member in planned]  # and so in the space estimate
    assert estimate_size(LocalFS(), home, "backup", KM) == sum(os.path.getsize(s) for s, _ in planned)
    assert validate_package(rep.zip_path)[1] == []


def test_backup_never_carries_the_addons_database(tmp_path):
    home = make_profile(tmp_path / "h")
    for suffix in ("-wal", "-shm", "-journal"):
        put(home, "userdata/Database/Addons33.db" + suffix, "x")
        put(home, "userdata/Database/Textures13.db" + suffix, "x")
    put(home, "userdata/Database/Addons27.db", "old")
    rep = build_package(LocalFS(), home, str(tmp_path / "k.zip"), META_BACKUP, KM)
    names = zip_names(rep.zip_path)
    assert [n for n in names if "/Addons" in n or "/Textures" in n] == []
    assert "userdata/Database/MyVideos131.db" in names
    assert validate_package(rep.zip_path)[1] == []
    # The database is still read for the manifest, even though it is not carried.
    assert rep.manifest.origins["plugin.video.seren"] == "repository.vagval"


# ---- the manifest ----------------------------------------------------------------------------------


def test_manifest_is_written_into_the_zip_and_members_are_sorted(tmp_path):
    home = make_profile(tmp_path / "h")
    for meta in (META_BACKUP,):
        rep = build_package(LocalFS(), home, str(tmp_path / (meta.kind + ".zip")), meta, KM)
        names = zip_names(rep.zip_path)
        assert names == sorted(names) and "build.json" in names
        assert load_manifest(zip_read(rep.zip_path, "build.json")) == rep.manifest
        assert (rep.manifest.kind, rep.manifest.id, rep.manifest.version) == (meta.kind, meta.id, meta.version)
        assert (rep.manifest.kodi_min, rep.manifest.kodi_max) == (meta.kodi_min, meta.kodi_max)
        assert rep.manifest.name == meta.name
        assert rep.overlay == rep.manifest.settings
        assert validate_package(rep.zip_path)[1] == []


def test_backup_manifest_lists_the_same_addons_and_binaries(tmp_path):
    rep = build_package(LocalFS(), make_profile(tmp_path / "h"), str(tmp_path / "k.zip"), META_BACKUP, KM)
    assert rep.manifest.enable == ["plugin.video.seren", "repository.vagval", "skin.estuary"]
    assert rep.manifest.binary_addons == ["inputstream.adaptive"]


def test_origins_come_from_the_highest_addons_database(tmp_path):
    home = make_profile(tmp_path / "h")
    for name, origin in (("Addons9.db", "repo.nine"), ("Addons27.db", "repo.old")):
        path = os.path.join(home, "userdata", "Database", name)
        with closing(sqlite3.connect(path)) as conn:
            conn.execute(ADDONS_DB_SCHEMA)
            conn.execute("INSERT INTO installed (addonID, origin) VALUES ('plugin.video.seren', ?)", (origin,))
            conn.commit()
    rep = build_package(LocalFS(), home, str(tmp_path / "b.zip"), META_BACKUP, KM)
    assert rep.manifest.origins["plugin.video.seren"] == "repository.vagval"  # 33 beats 27 and 9, numerically


@pytest.mark.parametrize("data", [b"not a database", None])
def test_origins_are_empty_when_the_addons_database_is_unusable_or_missing(tmp_path, data):
    home = make_profile(tmp_path / "h")
    db = os.path.join(home, "userdata", "Database", "Addons33.db")
    if data is None:
        os.remove(db)
    else:
        put(home, "userdata/Database/Addons33.db", data)
    rep = build_package(LocalFS(), home, str(tmp_path / "b.zip"), META_BACKUP, KM)
    assert rep.manifest.origins == {}


def test_skin_and_settings_follow_guisettings(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, "userdata/guisettings.xml", '<settings><setting id="lookandfeel.skin">skin.aeon</setting></settings>')
    rep = build_package(LocalFS(), home, str(tmp_path / "b.zip"), META_BACKUP, KM)
    assert rep.manifest.skin == "skin.aeon" and rep.manifest.settings == {"lookandfeel.skin": "skin.aeon"}


def test_missing_guisettings_means_no_settings_and_the_default_skin(tmp_path):
    home = make_profile(tmp_path / "h")
    os.remove(os.path.join(home, "userdata", "guisettings.xml"))
    rep = build_package(LocalFS(), home, str(tmp_path / "b.zip"), META_BACKUP, KM)
    assert rep.manifest.skin == "skin.estuary" and rep.manifest.settings == {}


def test_an_unusable_guisettings_goes_in_as_it_is_without_an_overlay(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, "userdata/guisettings.xml", "<settings")
    rep = build_package(LocalFS(), home, str(tmp_path / "k.zip"), META_BACKUP, KM)
    assert rep.manifest.settings == {} and "userdata/guisettings.xml" in zip_names(rep.zip_path)


# ---- logins and the owner's profile --------------------------------------------------------------------


def test_a_backup_does_not_check_logins(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, SEREN_XML, "<settings")
    rep = build_package(LocalFS(), home, str(tmp_path / "k.zip"), META_BACKUP, KM)
    assert zip_read(rep.zip_path, SEREN_XML) == b"<settings"


def test_a_backup_keeps_a_filled_settings_database_as_it_is(tmp_path):
    home = make_profile(tmp_path / "h")
    rep = build_package(LocalFS(), home, str(tmp_path / "k.zip"), META_BACKUP, KM)
    assert fen_values(db_from_zip(tmp_path, rep.zip_path, FEN_DB))["rd.token"] == "abc"


def test_packaging_leaves_the_owners_profile_alone(tmp_path):
    home = make_profile(tmp_path / "h")
    before = snapshot(home)
    build_package(LocalFS(), home, str(tmp_path / "k.zip"), META_BACKUP, KM)
    assert snapshot(home) == before
    assert fen_values(os.path.join(home, *FEN_DB.split("/")))["rd.token"] == "abc"


def test_a_backup_keeps_a_wal_only_change_in_its_own_wal_file(tmp_path):
    """A backup copies the settings database as it is; changes only in its -wal file travel with it."""
    home = make_profile(tmp_path / "h")
    db = os.path.join(home, *FEN_DB.split("/"))
    live = sqlite3.connect(db)
    try:
        live.execute("PRAGMA journal_mode = WAL")
        live.execute("PRAGMA wal_autocheckpoint = 0")
        live.execute("UPDATE settings SET setting_value = '9' WHERE setting_id = 'results.sort_type'")
        live.commit()
        wal = read(db + "-wal")
        assert wal
        rep = build_package(LocalFS(), home, str(tmp_path / "k.zip"), META_BACKUP, KM)
    finally:
        live.close()
    assert FEN_DB + "-wal" in zip_names(rep.zip_path)
    assert zip_read(rep.zip_path, FEN_DB + "-wal") == wal


# ---- folders the packager cannot ship ----------------------------------------------------------------


@pytest.mark.parametrize("meta", [META_BACKUP], ids=["backup"])
def test_unusable_addon_folders_are_skipped_and_reported(tmp_path, meta):
    home = make_profile(tmp_path / "h")
    put(home, "addons/noxml/readme.txt", "nothing")
    put(home, "addons/badxml/addon.xml", "<addon")
    put(home, "addons/wrongid/addon.xml", '<addon id="someone.else" version="1"/>')
    put(home, "addons/bogus.encoding/addon.xml", '<?xml version="1.0" encoding="bogus"?><addon id="bogus.encoding"/>')
    put(home, "addons/noid/addon.xml", '<addon version="1"/>')
    rep = build_package(LocalFS(), home, str(tmp_path / "x.zip"), meta, KM)

    assert rep.skipped == sorted(rep.skipped)
    assert "addons/noxml: no readable addon.xml" in rep.skipped
    for folder in ("badxml", "wrongid", "bogus.encoding", "noid"):
        assert len([s for s in rep.skipped if s.startswith("addons/%s: " % folder)]) == 1
    assert len(rep.skipped) == 5
    left_out = ("noxml", "badxml", "wrongid", "bogus.encoding", "noid")
    assert [n for n in zip_names(rep.zip_path) if n.split("/")[1:2] and n.split("/")[1] in left_out] == []
    assert rep.manifest.enable == ["plugin.video.seren", "repository.vagval", "skin.estuary"]
    assert validate_package(rep.zip_path)[1] == []


def test_a_clean_profile_skips_nothing(tmp_path):
    rep = build_package(LocalFS(), make_profile(tmp_path / "h"), str(tmp_path / "b.zip"), META_BACKUP, KM)
    assert rep.skipped == []


@pytest.mark.skipif(os.name == "nt", reason="a backslash cannot be part of a Windows file name")
def test_names_that_would_fail_validation_are_skipped_and_reported(tmp_path):
    home = make_profile(tmp_path / "h")
    put(home, "userdata/addon_data/plugin.video.seren/odd\\name.json", "{}")
    put(home, "addons/plugin.video.odd/addon.xml", '<addon id="plugin.video.odd" version="1"/>')
    put(home, "addons/plugin.video.odd/we\\ird.py", "x")
    rep = build_package(LocalFS(), home, str(tmp_path / "k.zip"), META_BACKUP, KM)
    assert sorted(rep.skipped) == [
        "addons/plugin.video.odd: unsafe file name we\\ird.py",
        "userdata/addon_data/plugin.video.seren/odd\\name.json: unsafe path",
    ]
    assert validate_package(rep.zip_path)[1] == []


# ---- the zip file ------------------------------------------------------------------------------------

BIG = "addons/plugin.video.seren/resources/big.bin"
BIG_DATA = b"".join(n.to_bytes(4, "big") for n in range(800000))  # 3.2 MB, more than one chunk


class ChunkSpyFS(LocalFS):
    """A LocalFS that records which files were read whole and which in chunks."""

    def __init__(self):
        self.whole = []
        self.chunked = []

    def read_bytes(self, p):
        self.whole.append(p)
        return super().read_bytes(p)

    def iter_chunks(self, p, size=1 << 20):
        self.chunked.append((p, size))
        return super().iter_chunks(p, size)


def writestr_copy(src, dst):
    """src written again the way the packager wrote zips before it streamed them: each member with writestr."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(str(dst), "w", zipfile.ZIP_DEFLATED) as zout:
        for old in zin.infolist():
            info = zipfile.ZipInfo(old.filename, old.date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = old.external_attr
            zout.writestr(info, zin.read(old))
    return str(dst)


@pytest.mark.parametrize("meta", [META_BACKUP], ids=["backup"])
def test_members_are_streamed_into_the_zip(tmp_path, meta):
    home = make_profile(tmp_path / "h")
    big = put(home, BIG, BIG_DATA)
    fs = ChunkSpyFS()
    rep = build_package(fs, home, str(tmp_path / "p.zip"), meta, KM)
    assert big not in fs.whole and (big, 1 << 20) in fs.chunked
    assert zip_read(rep.zip_path, BIG) == BIG_DATA


@pytest.mark.parametrize("meta", [META_BACKUP], ids=["backup"])
def test_streaming_writes_the_same_zip_as_writestr(tmp_path, meta):
    home = make_profile(tmp_path / "h")
    put(home, BIG, BIG_DATA)
    rep = build_package(LocalFS(), home, str(tmp_path / "p.zip"), meta, KM)
    assert sha256_of(writestr_copy(rep.zip_path, tmp_path / "ref.zip")) == rep.sha256
    with zipfile.ZipFile(rep.zip_path) as zf:
        assert {(i.date_time, i.external_attr) for i in zf.infolist()} == {((1980, 1, 1, 0, 0, 0), 0o644 << 16)}


def test_a_member_that_cannot_be_read_while_zipping_is_a_package_error(tmp_path):
    class BreaksMidway(LocalFS):
        def iter_chunks(self, p, size=1 << 20):
            if p.endswith("big.bin"):
                yield b"start"
                raise OSError(5, "Input/output error")
            for chunk in super().iter_chunks(p, size):
                yield chunk

    home = make_profile(tmp_path / "h")
    put(home, BIG, BIG_DATA)
    out = tmp_path / "p.zip"
    with pytest.raises(PackageError) as e:
        build_package(BreaksMidway(), home, str(out), META_BACKUP, KM)
    assert "cannot read %s" % BIG in str(e.value) and not out.exists()


def test_the_same_profile_gives_the_same_zip(tmp_path):
    home = make_profile(tmp_path / "h")
    first = build_package(LocalFS(), home, str(tmp_path / "1.zip"), META_BACKUP, KM)
    second = build_package(LocalFS(), home, str(tmp_path / "2.zip"), META_BACKUP, KM)
    assert first.sha256 == second.sha256


def test_out_zip_folder_is_created_and_no_part_file_is_left(tmp_path):
    out = tmp_path / "dist" / "sub" / "b.zip"
    rep = build_package(LocalFS(), make_profile(tmp_path / "h"), str(out), META_BACKUP, KM)
    assert rep.zip_path == str(out) and os.listdir(str(out.parent)) == ["b.zip"]


def test_a_failed_self_check_raises_and_leaves_no_zip(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "validate_package", lambda *a, **k: (None, ["something is wrong"]))
    out = tmp_path / "b.zip"
    out.write_bytes(b"older")
    with pytest.raises(PackageError) as e:
        build_package(LocalFS(), make_profile(tmp_path / "h"), str(out), META_BACKUP, KM)
    assert e.value.problems == ["something is wrong"]
    assert out.read_bytes() == b"older" and sorted(os.listdir(str(tmp_path))) == ["b.zip", "h"]


def test_an_unknown_kind_is_a_package_error(tmp_path):
    meta = PackageMeta(kind="mirror", id="x", version="1", **KODI_21)
    with pytest.raises(PackageError) as e:
        build_package(LocalFS(), make_profile(tmp_path / "h"), str(tmp_path / "x.zip"), meta, KM)
    assert "mirror" in str(e.value)


def test_package_error_keeps_its_problems():
    err = PackageError(["a", "b"])
    assert err.problems == ["a", "b"] and "a" in str(err)


def test_sha256_file(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"x" * 3_000_000)
    assert package.sha256_file(str(path)) == hashlib.sha256(b"x" * 3_000_000).hexdigest()


def test_an_unwritable_destination_is_a_package_error(tmp_path):
    home = make_profile(tmp_path / "h")
    (tmp_path / "file").write_bytes(b"not a folder")
    with pytest.raises(PackageError) as e:  # the folder for the zip cannot be made
        build_package(LocalFS(), home, str(tmp_path / "file" / "sub" / "b.zip"), META_BACKUP, KM)
    assert "cannot write the package" in str(e.value)

    (tmp_path / "taken").mkdir()
    with pytest.raises(PackageError) as e:  # a folder is where the zip should go
        build_package(LocalFS(), home, str(tmp_path / "taken"), META_BACKUP, KM)
    assert "cannot write the package" in str(e.value)
    assert sorted(os.listdir(str(tmp_path))) == ["file", "h", "taken"]  # no .part left behind


def test_a_full_disk_is_a_package_error(tmp_path, monkeypatch):
    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(package, "_write_zip", full)
    out = tmp_path / "b.zip"
    with pytest.raises(PackageError) as e:
        build_package(LocalFS(), make_profile(tmp_path / "h"), str(out), META_BACKUP, KM)
    assert "No space left" in str(e.value) and not out.exists()


def test_a_missing_temp_folder_is_a_package_error(tmp_path):
    with pytest.raises(PackageError) as e:
        home = make_profile(tmp_path / "h")
        build_package(LocalFS(), home, str(tmp_path / "b.zip"), META_BACKUP, KM, tmp_dir=str(tmp_path / "none"))
    assert "cannot write the package" in str(e.value)


def test_the_temp_workdir_goes_under_tmp_dir_and_is_removed(tmp_path, monkeypatch):
    made = []
    real = package.tempfile.mkdtemp

    def spy(*args, **kwargs):
        made.append(real(*args, **kwargs))
        return made[-1]

    monkeypatch.setattr(package.tempfile, "mkdtemp", spy)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    home = make_profile(tmp_path / "h")
    build_package(LocalFS(), home, str(tmp_path / "b.zip"), META_BACKUP, KM, tmp_dir=str(tmp))
    assert made and all(path.startswith(str(tmp) + os.sep) for path in made)  # every temp copy, none in the system temp
    assert os.listdir(str(tmp)) == []


# ---- everything goes through the FS --------------------------------------------------------------------


@pytest.mark.parametrize("meta", [META_BACKUP], ids=["backup"])
def test_the_profile_is_read_only_through_the_fs(tmp_path, meta):
    home = make_profile(tmp_path / "h")
    files = {"special://home/" + rel.replace(os.sep, "/"): data for rel, data in snapshot(home).items()}
    mem = MemFS(files)
    via_mem = build_package(mem, "special://home", str(tmp_path / "mem.zip"), meta, KM)
    via_local = build_package(LocalFS(), home, str(tmp_path / "local.zip"), meta, KM)
    assert via_mem.sha256 == via_local.sha256
    assert via_mem.manifest == via_local.manifest and via_mem.manifest.origins
    assert "special://home/userdata/addon_data/plugin.video.seren/settings.xml" in mem.reads
