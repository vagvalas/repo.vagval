import base64
import json
import os
import shutil
import sqlite3
import xml.etree.ElementTree as ET
from contextlib import closing
from dataclasses import FrozenInstanceError

import pytest

from vagval.core.fs import LocalFS
from vagval.core.keepmap import (
    KeepEntry,
    KeepmapError,
    StoreUnreadableError,
    collect_logins,
    credential_problems,
    find_filled,
    load_keepmap,
    merge_settings_xml,
    restore_logins,
    scrub_settings_db,
    scrub_settings_xml,
    settings_db_members,
    without_logins,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLISHED_KEEPMAP = os.path.join(ROOT, "builds", "keepmap.json")
ADDON_KEEPMAP = os.path.join(ROOT, "matrix", "plugin.program.vagval", "resources", "keepmap.json")


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


KM = load_keepmap(read(PUBLISHED_KEEPMAP))

SEREN_XML = "userdata/addon_data/plugin.video.seren/settings.xml"
FEN_DB_MEMBER = "userdata/addon_data/plugin.video.fenlight/databases/settings.db"
YOUTUBE_FILE = "userdata/addon_data/plugin.video.youtube/access_manager.json"
PLACEHOLDER = "empty_setting"
YOUTUBE_JSON = b'{"access_manager": {"users": {"main": {"access_token": "yt-secret"}}}}'


# ---- helpers ---------------------------------------------------------------------------------------


def seren_xml(trakt_auth=None, **others):
    """A Seren settings.xml; keyword names stand for setting ids with "_" read as ".", like trakt_auth."""
    settings = dict(others)
    if trakt_auth is not None:
        settings["trakt.auth"] = trakt_auth
    body = "".join('<setting id="%s">%s</setting>' % (k.replace("_", "."), v) for k, v in settings.items())
    return ('<settings version="2">%s</settings>' % body).encode("utf-8")


def reader(files):
    return lambda name: files[name]


def file_reader(path):
    return lambda name: read(path)


def settings_db(path, rows):
    """A Fen-style settings DB at path; rows maps setting_id -> (value, default)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(
            "CREATE TABLE settings (setting_id text not null unique, setting_type text, "
            "setting_default text, setting_value text)"
        )
        conn.executemany(
            "INSERT INTO settings VALUES (?, 'string', ?, ?)",
            [(sid, default, value) for sid, (value, default) in rows.items()],
        )
        conn.commit()
    return path


def fen_db(tmp_path, rows):
    return settings_db(str(tmp_path / "settings.db"), rows)


def value(db, setting_id):
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute("SELECT setting_value FROM settings WHERE setting_id = ?", (setting_id,)).fetchone()[0]


def b64(data):
    return base64.b64encode(data).decode("ascii")


def addon_path(home, addon_id, *parts):
    return os.path.join(home, "userdata", "addon_data", addon_id, *parts)


def fen_db_path(home, addon_id="plugin.video.fenlight"):
    return addon_path(home, addon_id, "databases", "settings.db")


def profile_with_logins(tmp_path):
    home = str(tmp_path / "Βαγγέλης")
    LocalFS().write_bytes(addon_path(home, "plugin.video.seren", "settings.xml"), seren_xml(trakt_auth="T", other="keep"))
    settings_db(
        fen_db_path(home),
        {"rd.token": ("abc", PLACEHOLDER), "pm.token": (PLACEHOLDER, PLACEHOLDER), "other.setting": ("x", "x")},
    )
    LocalFS().write_bytes(addon_path(home, "plugin.video.youtube", "access_manager.json"), YOUTUBE_JSON)
    return home


def wipe_addon_data(home):
    shutil.rmtree(os.path.join(home, "userdata", "addon_data"))


def fen_db_empty(home):
    settings_db(fen_db_path(home), {"rd.token": (PLACEHOLDER, PLACEHOLDER), "pm.token": (PLACEHOLDER, PLACEHOLDER)})


def keepmap_json(**addons):
    return json.dumps({"schema": 1, "addons": addons}).encode("utf-8")


# ---- the data file ---------------------------------------------------------------------------------


def test_load_keepmap_reads_every_store_kind():
    seren = KM["plugin.video.seren"]
    assert (seren.addon_id, seren.store) == ("plugin.video.seren", "xml")
    assert seren.settings[:2] == ("trakt.auth", "trakt.refresh") and seren.files == ()
    fen = KM["plugin.video.fenlight"]
    assert (fen.store, fen.db, fen.table, fen.key, fen.value, fen.default) == (
        "db", "databases/settings.db", "settings", "setting_id", "setting_value", "setting_default")
    assert "rd.token" in fen.settings
    youtube = KM["plugin.video.youtube"]
    assert youtube.store == "file" and youtube.files == ("access_manager.json", "api_keys.json")
    assert youtube.settings == ()


def test_keep_entry_is_frozen():
    with pytest.raises(FrozenInstanceError):
        KM["plugin.video.seren"].store = "db"  # type: ignore[misc]


def test_settings_db_members():
    assert settings_db_members(KM) == {
        "userdata/addon_data/plugin.video.fenlight/databases/settings.db",
        "userdata/addon_data/plugin.video.fen/databases/settings.db",
    }


GOOD_XML_ENTRY = {"store": "xml", "settings": ["a"]}
GOOD_DB_ENTRY = {"store": "db", "db": "databases/settings.db", "table": "settings", "key": "setting_id",
                 "value": "setting_value", "default": "setting_default", "settings": ["a"]}


@pytest.mark.parametrize(
    "data",
    [
        b"{",
        b"[]",
        b'{"schema": 2, "addons": {}}',
        b'{"schema": true, "addons": {}}',
        b'{"addons": {}}',
        b'{"schema": 1}',
        b'{"schema": 1, "addons": []}',
        keepmap_json(**{"x.y": "nope"}),
        keepmap_json(**{"x.y": {"store": "registry", "settings": ["a"]}}),
        keepmap_json(**{"x.y": {"store": "xml"}}),
        keepmap_json(**{"x.y": {"store": "xml", "settings": []}}),
        keepmap_json(**{"x.y": {"store": "xml", "settings": [1]}}),
        keepmap_json(**{"x.y": {"store": "file", "files": []}}),
        keepmap_json(**{"x.y": {"store": "file", "files": ["../../evil.json"]}}),
        keepmap_json(**{"x.y": {"store": "file", "files": ["/abs.json"]}}),
        keepmap_json(**{"x.y": {"store": "file", "files": ["dir/"]}}),
        keepmap_json(**{"../x": GOOD_XML_ENTRY}),
        keepmap_json(**{"a/b": GOOD_XML_ENTRY}),
        keepmap_json(**{"": GOOD_XML_ENTRY}),
        keepmap_json(**{"x.y": dict(GOOD_DB_ENTRY, db="../settings.db")}),
        keepmap_json(**{"x.y": dict(GOOD_DB_ENTRY, table="settings; DROP TABLE settings")}),
        keepmap_json(**{"x.y": dict(GOOD_DB_ENTRY, key='a"b')}),
        keepmap_json(**{"x.y": {k: v for k, v in GOOD_DB_ENTRY.items() if k != "default"}}),
    ],
)
def test_load_keepmap_rejects_bad_data(data):
    with pytest.raises(KeepmapError):
        load_keepmap(data)


def test_load_keepmap_accepts_a_byte_order_mark_and_ignores_unknown_fields():
    km = load_keepmap(b"\xef\xbb\xbf" + keepmap_json(**{"x.y": dict(GOOD_XML_ENTRY, note="hello")}))
    assert km == {"x.y": KeepEntry("x.y", "xml", settings=("a",))}


def test_keepmap_knows_real_debrids_own_addon():
    rd = KM["plugin.video.realdebrid"]
    assert rd.store == "xml" and rd.settings == ("access_token", "refresh_token", "client_secret", "client_id")


def test_keepmap_knows_umbrellas_logins():
    umbrella = KM["plugin.video.umbrella"]
    assert umbrella.store == "xml"
    assert {"plexshare.url", "plexshare.sourceTitle", "plex.device_id", "punchplay.deviceid", "simkljoindate",
            "trakt.user.name", "offcloudAuthInfo"} <= set(umbrella.settings)
    assert any(s.endswith(".baseurl") for s in umbrella.settings)  # a self-hosted service's address


def test_bundled_keepmap_matches_published():
    assert load_keepmap(read(PUBLISHED_KEEPMAP)) == load_keepmap(read(ADDON_KEEPMAP))
    assert read(PUBLISHED_KEEPMAP) == read(ADDON_KEEPMAP)


# ---- find_filled -----------------------------------------------------------------------------------


def test_find_filled_xml():
    assert find_filled([SEREN_XML], reader({SEREN_XML: seren_xml(trakt_auth="TOKEN")}), KM) == ["plugin.video.seren:trakt.auth"]


def test_default_marked_is_not_filled():
    xml = b'<settings version="2"><setting id="trakt.auth" default="true">x</setting></settings>'
    assert find_filled([SEREN_XML], reader({SEREN_XML: xml}), KM) == []


def test_find_filled_xml_reads_value_attribute_and_skips_blanks():
    xml = (
        b'<settings><setting id="trakt.auth" value="OLDSTYLE"/>'
        b'<setting id="rd.auth" value="">ignored text</setting>'  # the attribute wins, and it is empty
        b'<setting id="rd.refresh">   </setting>'
        b'<setting id="rd.secret"/>'
        b'<setting id="premiumize.token">pm</setting>'
        b'<setting id="not.a.login">fine</setting></settings>'
    )
    assert find_filled([SEREN_XML], reader({SEREN_XML: xml}), KM) == [
        "plugin.video.seren:premiumize.token",
        "plugin.video.seren:trakt.auth",
    ]


def test_find_filled_xml_looks_inside_nested_elements():
    xml = b'<settings><category id="c"><setting id="trakt.auth">T</setting></category></settings>'
    assert find_filled([SEREN_XML], reader({SEREN_XML: xml}), KM) == ["plugin.video.seren:trakt.auth"]


def test_find_filled_db_ignores_placeholder(tmp_path):
    db = fen_db(tmp_path, {"rd.token": ("abc", PLACEHOLDER), "pm.token": (PLACEHOLDER, PLACEHOLDER)})
    assert find_filled([FEN_DB_MEMBER], file_reader(db), KM) == ["plugin.video.fenlight:rd.token"]


def test_find_filled_db_treats_null_and_empty_as_unfilled_and_skips_unlisted(tmp_path):
    db = fen_db(tmp_path, {"rd.token": (None, PLACEHOLDER), "pm.token": ("", PLACEHOLDER), "unlisted": ("abc", PLACEHOLDER),
                           "ad.token": ("abc", None), "oc.token": ("same", "same")})
    assert find_filled([FEN_DB_MEMBER], file_reader(db), KM) == ["plugin.video.fenlight:ad.token"]


def test_find_filled_db_without_the_table_is_empty(tmp_path):
    path = str(tmp_path / "settings.db")
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE other (a text)")
        conn.commit()
    assert find_filled([FEN_DB_MEMBER], file_reader(path), KM) == []


def test_find_filled_db_that_is_not_a_database_fails_closed():
    with pytest.raises(KeepmapError):
        find_filled([FEN_DB_MEMBER], reader({FEN_DB_MEMBER: b"this is not sqlite" * 20}), KM)


def test_find_filled_leaves_no_temp_files(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    db = fen_db(src, {"rd.token": ("abc", PLACEHOLDER)})
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    assert find_filled([FEN_DB_MEMBER], file_reader(db), KM, tmp_dir=str(scratch)) == ["plugin.video.fenlight:rd.token"]
    assert list(scratch.iterdir()) == []


def test_find_filled_file_store():
    files = {YOUTUBE_FILE: YOUTUBE_JSON, "userdata/addon_data/plugin.video.youtube/api_keys.json": b""}
    assert find_filled(list(files), reader(files), KM) == ["plugin.video.youtube:access_manager.json"]


def test_find_filled_ignores_members_that_are_not_stores():
    names = ["userdata/addon_data/plugin.video.seren/other.xml", "addons/plugin.video.seren/settings.xml"]
    assert find_filled(names, reader({}), KM) == []


def test_find_filled_matches_member_names_case_insensitively():
    name = "Userdata/Addon_Data/Plugin.Video.Seren/Settings.XML"
    assert find_filled([name], reader({name: seren_xml(trakt_auth="TOKEN")}), KM) == ["plugin.video.seren:trakt.auth"]


def test_find_filled_malformed_xml_fails_closed():
    with pytest.raises(KeepmapError):
        find_filled([SEREN_XML], reader({SEREN_XML: b'<settings><setting id="trakt.auth">TOKEN'}), KM)


def test_find_filled_is_sorted_across_addons(tmp_path):
    db = fen_db(tmp_path, {"rd.token": ("abc", PLACEHOLDER)})
    files = {SEREN_XML: seren_xml(trakt_auth="T"), YOUTUBE_FILE: YOUTUBE_JSON}
    read_any = lambda name: read(db) if name == FEN_DB_MEMBER else files[name]
    assert find_filled([YOUTUBE_FILE, FEN_DB_MEMBER, SEREN_XML], read_any, KM) == [
        "plugin.video.fenlight:rd.token",
        "plugin.video.seren:trakt.auth",
        "plugin.video.youtube:access_manager.json",
    ]


# ---- scrub -----------------------------------------------------------------------------------------


def test_scrub_xml_removes_only_listed():
    out = scrub_settings_xml(seren_xml(trakt_auth="T", other="keep"), ["trakt.auth"])
    assert b"T<" not in out and b"keep" in out


def test_scrub_xml_result_parses_and_is_not_filled():
    out = scrub_settings_xml(seren_xml(trakt_auth="TOKEN", rd_auth="R", other="keep"), KM["plugin.video.seren"].settings)
    root = ET.fromstring(out)
    assert root.get("version") == "2"
    assert [(s.get("id"), s.text) for s in root] == [("other", "keep")]
    assert find_filled([SEREN_XML], reader({SEREN_XML: out}), KM) == []


def test_scrub_xml_removes_old_style_and_default_marked_elements():
    xml = (b'<settings><setting id="trakt.auth" value="OLD"/><setting id="rd.auth" default="true">x</setting>'
           b'<setting id="keep.me" value="v"/></settings>')
    root = ET.fromstring(scrub_settings_xml(xml, ["trakt.auth", "rd.auth"]))
    assert [s.get("id") for s in root] == ["keep.me"]


def test_scrub_xml_with_nothing_to_remove_returns_the_input_unchanged():
    xml = b'<settings version="2">\n  <setting id="a">1</setting>\n</settings>\n'
    assert scrub_settings_xml(xml, ["trakt.auth"]) == xml


def test_scrub_xml_malformed_raises():
    with pytest.raises(KeepmapError):
        scrub_settings_xml(b"<settings", ["a"])


def test_scrub_db_sets_default(tmp_path):
    db = fen_db(tmp_path, {"rd.token": ("abc", PLACEHOLDER)})
    scrub_settings_db(db, KM["plugin.video.fenlight"])
    assert value(db, "rd.token") == PLACEHOLDER


def test_scrub_db_leaves_unlisted_rows_and_unfilled_rows(tmp_path):
    db = fen_db(tmp_path, {"rd.token": ("abc", PLACEHOLDER), "pm.token": (PLACEHOLDER, PLACEHOLDER), "skin.choice": ("fancy", "plain")})
    scrub_settings_db(db, KM["plugin.video.fenlight"])
    assert (value(db, "rd.token"), value(db, "pm.token"), value(db, "skin.choice")) == (PLACEHOLDER, PLACEHOLDER, "fancy")
    assert find_filled([FEN_DB_MEMBER], file_reader(db), KM) == []


def test_scrub_db_leaves_no_trace_of_the_old_value_in_the_file(tmp_path):
    # Long enough to spill onto overflow pages, which a plain UPDATE leaves behind unzeroed on the freelist.
    secret = "SECRET-RD-TOKEN-" + "x" * 6000
    db = fen_db(tmp_path, {"rd.token": (secret, PLACEHOLDER), "pm.token": (secret + "pm", PLACEHOLDER)})
    assert b"x" * 100 in read(db)
    scrub_settings_db(db, KM["plugin.video.fenlight"])
    assert b"SECRET-RD-TOKEN" not in read(db) and b"x" * 100 not in read(db)
    assert not os.path.exists(db + "-journal") and not os.path.exists(db + "-wal")


def test_scrub_db_without_the_table_is_a_no_op(tmp_path):
    path = str(tmp_path / "settings.db")
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE other (a text)")
        conn.commit()
    scrub_settings_db(path, KM["plugin.video.fenlight"])


def test_scrub_db_missing_file_raises_and_creates_nothing(tmp_path):
    missing = str(tmp_path / "nope.db")
    with pytest.raises(KeepmapError):
        scrub_settings_db(missing, KM["plugin.video.fenlight"])
    assert not os.path.exists(missing)


def test_scrub_db_not_a_database_raises(tmp_path):
    path = tmp_path / "settings.db"
    path.write_bytes(b"this is not sqlite" * 20)
    with pytest.raises(KeepmapError):
        scrub_settings_db(str(path), KM["plugin.video.fenlight"])


# ---- collect ---------------------------------------------------------------------------------------


def test_collect_logins_reads_every_store(tmp_path):
    home = profile_with_logins(tmp_path)
    assert collect_logins(LocalFS(), home, KM) == {
        "plugin.video.seren": {"trakt.auth": "T"},
        "plugin.video.fenlight": {"rd.token": "abc"},
        "plugin.video.youtube": {"access_manager.json": b64(YOUTUBE_JSON)},
    }


def test_collect_logins_of_an_empty_profile(tmp_path):
    assert collect_logins(LocalFS(), str(tmp_path), KM) == {}


def test_collect_logins_skips_defaults_blanks_and_unlisted(tmp_path):
    home = str(tmp_path)
    xml = (b'<settings version="2"><setting id="trakt.auth" default="true">x</setting>'
           b'<setting id="rd.auth">  </setting><setting id="trakt.username" value="vag"/>'
           b'<setting id="whatever">y</setting></settings>')
    LocalFS().write_bytes(addon_path(home, "plugin.video.seren", "settings.xml"), xml)
    LocalFS().write_bytes(addon_path(home, "plugin.video.youtube", "access_manager.json"), b"")
    assert collect_logins(LocalFS(), home, KM) == {"plugin.video.seren": {"trakt.username": "vag"}}


def test_collect_logins_keeps_a_value_exactly(tmp_path):
    home = str(tmp_path)
    LocalFS().write_bytes(addon_path(home, "plugin.video.seren", "settings.xml"), seren_xml(trakt_auth="a&amp;b &lt;c&gt;"))
    assert collect_logins(LocalFS(), home, KM) == {"plugin.video.seren": {"trakt.auth": "a&b <c>"}}


def test_collect_logins_skips_a_store_it_cannot_read(tmp_path):
    home = str(tmp_path)
    LocalFS().write_bytes(addon_path(home, "plugin.video.seren", "settings.xml"), b"<settings><setting")
    LocalFS().write_bytes(fen_db_path(home), b"this is not sqlite" * 20)
    LocalFS().write_bytes(addon_path(home, "plugin.video.youtube", "api_keys.json"), b'{"k": 1}')
    assert collect_logins(LocalFS(), home, KM) == {"plugin.video.youtube": {"api_keys.json": b64(b'{"k": 1}')}}


def test_collect_logins_skips_a_malformed_database(tmp_path):
    home = str(tmp_path)
    rows = {"rd.token": ("abc", PLACEHOLDER)}
    rows.update({"filler.%d" % i: ("v" * 50, "d") for i in range(200)})
    path = settings_db(fen_db_path(home), rows)
    damaged = bytearray(read(path))
    damaged[100:140] = b"\xff" * 40  # "database disk image is malformed"
    LocalFS().write_bytes(path, bytes(damaged))
    assert collect_logins(LocalFS(), home, KM) == {}


def other_layout_db(path):
    """A Fen-style settings DB of another version of the addon: the table is there, the default column is not."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE settings (setting_id text not null unique, setting_value text)")
        conn.execute("INSERT INTO settings VALUES ('rd.token', 'abc')")
        conn.commit()
    return path


def test_collect_logins_skips_a_settings_database_of_another_layout_and_says_so(tmp_path):
    home = profile_with_logins(tmp_path)
    os.remove(fen_db_path(home))
    other_layout_db(fen_db_path(home))
    skipped = []
    saved = collect_logins(LocalFS(), home, KM, skipped=skipped)
    assert saved == {
        "plugin.video.seren": {"trakt.auth": "T"},
        "plugin.video.youtube": {"access_manager.json": b64(YOUTUBE_JSON)},
    }
    assert len(skipped) == 1 and skipped[0].startswith("plugin.video.fenlight: ")
    assert "no such column" in skipped[0]
    assert collect_logins(LocalFS(), home, KM) == saved  # skipped is optional


@pytest.mark.parametrize("message", ["no such table: settings", "no such column: setting_default"])
def test_a_layout_mismatch_is_content_not_an_unreadable_store(tmp_path, monkeypatch, message):
    home = profile_with_logins(tmp_path)

    def mismatch(*args, **kwargs):
        raise sqlite3.OperationalError(message)

    monkeypatch.setattr(sqlite3, "connect", mismatch)
    skipped = []
    saved = collect_logins(LocalFS(), home, KM, skipped=skipped)
    assert "plugin.video.fenlight" not in saved and "plugin.video.seren" in saved
    assert skipped == ["plugin.video.fenlight: cannot read the settings database: %s" % message]


def test_collect_logins_reports_every_store_skipped_for_its_content(tmp_path):
    home = str(tmp_path)
    LocalFS().write_bytes(addon_path(home, "plugin.video.seren", "settings.xml"), b"<settings><setting")
    LocalFS().write_bytes(fen_db_path(home), b"this is not sqlite" * 20)
    skipped = []
    assert collect_logins(LocalFS(), home, KM, skipped=skipped) == {}
    assert [line.split(":")[0] for line in skipped] == ["plugin.video.seren", "plugin.video.fenlight"]


def test_find_filled_still_stops_on_a_database_of_another_layout(tmp_path):
    path = other_layout_db(str(tmp_path / "settings.db"))
    with pytest.raises(KeepmapError) as e:
        find_filled([FEN_DB_MEMBER], file_reader(path), KM)
    assert not isinstance(e.value, StoreUnreadableError) and "no such column" in str(e.value)


def test_scrub_db_of_another_layout_raises_and_writes_no_column_name_as_a_value(tmp_path):
    # SQLite reads a double-quoted name it cannot find as a string: "setting_default" must never become a value.
    path = other_layout_db(str(tmp_path / "settings.db"))
    with pytest.raises(KeepmapError, match="no such column"):
        scrub_settings_db(path, KM["plugin.video.fenlight"])
    assert value(path, "rd.token") == "abc"


def test_store_unreadable_error_is_a_keepmap_error():
    assert issubclass(StoreUnreadableError, KeepmapError)


def test_collect_logins_raises_when_a_database_is_locked(tmp_path, monkeypatch):
    home = profile_with_logins(tmp_path)
    locker = sqlite3.connect(fen_db_path(home), isolation_level=None)
    locker.execute("BEGIN EXCLUSIVE")  # another process holds the database
    real_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda path, *args, **kwargs: real_connect(path, timeout=0.05))
    try:
        with pytest.raises(StoreUnreadableError, match="plugin.video.fenlight.*locked"):
            collect_logins(LocalFS(), home, KM)
    finally:
        locker.execute("ROLLBACK")
        locker.close()


def test_collect_logins_raises_when_a_database_cannot_be_opened(tmp_path, monkeypatch):
    home = profile_with_logins(tmp_path)

    def cannot_open(*args, **kwargs):
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(sqlite3, "connect", cannot_open)
    with pytest.raises(StoreUnreadableError, match="plugin.video.fenlight.*unable to open"):
        collect_logins(LocalFS(), home, KM)


def test_collect_logins_propagates_io_errors_from_fs(tmp_path):
    home = profile_with_logins(tmp_path)

    class Denied(LocalFS):
        def read_bytes(self, p):
            raise PermissionError(13, "denied", p)

    with pytest.raises(OSError):
        collect_logins(Denied(), home, KM)


# ---- restore ---------------------------------------------------------------------------------------


def test_collect_and_restore_round_trip(tmp_path):
    home = profile_with_logins(tmp_path)  # seren xml trakt.auth=T, fen db rd.token=abc, youtube access_manager.json
    saved = collect_logins(LocalFS(), home, KM)
    wipe_addon_data(home)
    fen_db_empty(home)  # fen db exists again, values default
    assert restore_logins(LocalFS(), home, saved, KM) == {}
    assert collect_logins(LocalFS(), home, KM) == saved
    assert LocalFS().read_bytes(addon_path(home, "plugin.video.youtube", "access_manager.json")) == YOUTUBE_JSON


def test_restore_db_waits_when_db_missing(tmp_path):
    saved = {"plugin.video.fenlight": {"rd.token": "abc"}}
    assert restore_logins(LocalFS(), str(tmp_path), saved, KM) == saved
    assert not os.path.exists(fen_db_path(str(tmp_path)))  # and it does not create the DB


def test_restore_db_waits_when_the_table_or_row_is_not_there_yet(tmp_path):
    home = str(tmp_path)
    saved = {"plugin.video.fenlight": {"rd.token": "abc", "pm.token": "pm"}}
    LocalFS().write_bytes(fen_db_path(home), b"")  # a database with no tables yet
    assert restore_logins(LocalFS(), home, saved, KM) == saved
    settings_db(fen_db_path(home) + ".new", {"rd.token": (PLACEHOLDER, PLACEHOLDER)})
    os.replace(fen_db_path(home) + ".new", fen_db_path(home))
    assert restore_logins(LocalFS(), home, saved, KM) == {"plugin.video.fenlight": {"pm.token": "pm"}}
    assert value(fen_db_path(home), "rd.token") == "abc"


def test_restore_db_that_is_not_a_database_waits(tmp_path):
    home = str(tmp_path)
    LocalFS().write_bytes(fen_db_path(home), b"this is not sqlite" * 20)
    saved = {"plugin.video.fenlight": {"rd.token": "abc"}}
    assert restore_logins(LocalFS(), home, saved, KM) == saved


def test_restore_applies_each_db_addon_to_its_own_db(tmp_path):
    home = str(tmp_path)
    for addon in ("plugin.video.fen", "plugin.video.fenlight"):
        settings_db(fen_db_path(home, addon), {"rd.token": (PLACEHOLDER, PLACEHOLDER)})
    saved = {"plugin.video.fen": {"rd.token": "fen-token"}, "plugin.video.fenlight": {"rd.token": "light-token"}}
    assert restore_logins(LocalFS(), home, saved, KM) == {}
    assert value(fen_db_path(home, "plugin.video.fen"), "rd.token") == "fen-token"
    assert value(fen_db_path(home, "plugin.video.fenlight"), "rd.token") == "light-token"


def test_restore_xml_creates_the_file_when_missing(tmp_path):
    home = str(tmp_path)
    assert restore_logins(LocalFS(), home, {"plugin.video.seren": {"trakt.auth": "T & <co>"}}, KM) == {}
    root = ET.fromstring(LocalFS().read_bytes(addon_path(home, "plugin.video.seren", "settings.xml")))
    assert root.tag == "settings" and root.get("version") == "2"
    assert [(s.get("id"), s.text, s.get("default")) for s in root] == [("trakt.auth", "T & <co>", None)]


def test_restore_xml_merges_into_an_existing_file(tmp_path):
    home = str(tmp_path)
    path = addon_path(home, "plugin.video.seren", "settings.xml")
    LocalFS().write_bytes(path, (
        b'<settings version="2"><setting id="trakt.auth" default="true"></setting>'
        b'<setting id="rd.auth">old</setting><setting id="other">keep</setting>'
        b'<setting id="trakt.username" value="old"/></settings>'))
    saved = {"plugin.video.seren": {"trakt.auth": "T", "rd.auth": "R", "trakt.username": "vag", "premiumize.token": "P"}}
    assert restore_logins(LocalFS(), home, saved, KM) == {}
    got = {s.get("id"): (s.text, s.get("value"), s.get("default")) for s in ET.fromstring(LocalFS().read_bytes(path))}
    assert got == {
        "trakt.auth": ("T", None, None),  # default mark dropped
        "rd.auth": ("R", None, None),
        "other": ("keep", None, None),
        "trakt.username": (None, "vag", None),  # old-style value attribute stays an attribute
        "premiumize.token": ("P", None, None),  # appended
    }


def test_restore_xml_replaces_a_corrupt_file(tmp_path):
    home = str(tmp_path)
    path = addon_path(home, "plugin.video.seren", "settings.xml")
    LocalFS().write_bytes(path, b"<settings><setting")
    assert restore_logins(LocalFS(), home, {"plugin.video.seren": {"trakt.auth": "T"}}, KM) == {}
    assert collect_logins(LocalFS(), home, KM) == {"plugin.video.seren": {"trakt.auth": "T"}}


def test_restore_file_store_writes_decoded_bytes(tmp_path):
    home = str(tmp_path)
    data = bytes(range(256))
    saved = {"plugin.video.youtube": {"api_keys.json": b64(data)}}
    assert restore_logins(LocalFS(), home, saved, KM) == {}
    assert LocalFS().read_bytes(addon_path(home, "plugin.video.youtube", "api_keys.json")) == data


def test_restore_ignores_what_the_keepmap_does_not_list(tmp_path):
    home = str(tmp_path)
    saved = {
        "plugin.video.seren": {"not.a.login": "x"},
        "plugin.video.youtube": {"../../escape.json": b64(b"x"), "notes.txt": b64(b"x"), "api_keys.json": "!!not base64!!"},
        "plugin.video.unknown": {"a": "b"},
    }
    assert restore_logins(LocalFS(), home, saved, KM) == {}
    assert LocalFS().walk_files(home) == []
    assert not os.path.exists(os.path.join(os.path.dirname(home), "escape.json"))


def test_restore_ignores_malformed_saved_data(tmp_path):
    saved = {"plugin.video.seren": "oops", "plugin.video.fenlight": {"rd.token": 5}, "plugin.video.youtube": None}
    assert restore_logins(LocalFS(), str(tmp_path), saved, KM) == {}  # type: ignore[arg-type]
    assert LocalFS().walk_files(str(tmp_path)) == []


def test_restore_nothing_is_a_no_op(tmp_path):
    assert restore_logins(LocalFS(), str(tmp_path), {}, KM) == {}
    assert LocalFS().walk_files(str(tmp_path)) == []


def test_restore_returns_only_the_pending_part(tmp_path):
    home = str(tmp_path)
    saved = {"plugin.video.seren": {"trakt.auth": "T"}, "plugin.video.fenlight": {"rd.token": "abc"}}
    assert restore_logins(LocalFS(), home, saved, KM) == {"plugin.video.fenlight": {"rd.token": "abc"}}
    assert collect_logins(LocalFS(), home, KM) == {"plugin.video.seren": {"trakt.auth": "T"}}


def test_restore_does_not_modify_its_input(tmp_path):
    saved = {"plugin.video.fenlight": {"rd.token": "abc"}}
    pending = restore_logins(LocalFS(), str(tmp_path), saved, KM)
    pending["plugin.video.fenlight"]["rd.token"] = "changed"
    assert saved == {"plugin.video.fenlight": {"rd.token": "abc"}}


# ---- logins in a preset (layouts, the preset maker) -----------------------------------------------


def test_without_logins_drops_keepmap_ids():
    assert without_logins("plugin.video.seren", {"trakt.auth": "T", "general.playstyle": "1"}, KM) == {"general.playstyle": "1"}


def test_without_logins_drops_what_looks_like_a_login_although_the_keepmap_does_not_list_it():
    values = {"realdebrid.token": "", "trakt.token": "abc", "autorefresh": True, "auth.enabled": "true",
              "trakt.refresh_interval": "5", "sources.timeout": "30"}  # fmt: skip
    assert without_logins("plugin.video.umbrella", values, KM) == {
        "autorefresh": True, "auth.enabled": "true", "trakt.refresh_interval": "5", "sources.timeout": "30"}


def test_credential_problems_lists_keepmap_and_suspect_settings():
    assert credential_problems("plugin.video.seren", {"trakt.auth": "T"}, KM) == ["plugin.video.seren:trakt.auth"]
    assert credential_problems("plugin.video.umbrella", {"trakt.token": "abc123", "realdebridtoken": "zz",
        "sources.timeout": "30", "auth.enabled": "true", "api_key": ""}, KM) == [
        "plugin.video.umbrella:realdebridtoken", "plugin.video.umbrella:trakt.token"]


def test_credential_problems_skips_blank_logins_and_numbers():
    assert credential_problems("plugin.video.seren", {"trakt.auth": "  ", "trakt.expires": "1700000000",
                                                      "cache.refresh": "-1.5"}, KM) == ["plugin.video.seren:trakt.expires"]


def test_login_ids_include_api_key_spellings_and_a_whole_word_pass():
    values = {"tmdb.api.key": "k1", "api-key": "k2", "API_KEY": "k3", "rd.pass": "p1", "pass": "p2",
              "ftp_pass_word": "p3", "bypass.mode": "auto", "passthrough": "on", "compass": "n",
              "sources.timeout": "30"}  # fmt: skip
    assert credential_problems("plugin.video.x", values, KM) == [
        "plugin.video.x:API_KEY", "plugin.video.x:api-key", "plugin.video.x:ftp_pass_word", "plugin.video.x:pass",
        "plugin.video.x:rd.pass", "plugin.video.x:tmdb.api.key"]
    assert without_logins("plugin.video.x", values, KM) == {
        "bypass.mode": "auto", "passthrough": "on", "compass": "n", "sources.timeout": "30"}


def test_a_switch_is_never_a_login():
    assert credential_problems("plugin.video.umbrella", {"autorefresh": True}, KM) == []
    assert credential_problems("plugin.video.seren", {"trakt.refresh": False}, KM) == []
    assert without_logins("plugin.video.seren", {"trakt.refresh": True, "trakt.auth": "T"}, KM) == {"trakt.refresh": True}


def test_merge_settings_xml_sets_values_and_drops_default_marks():
    out = ET.fromstring(merge_settings_xml(b'<settings version="2"><setting id="a" default="true">0</setting></settings>',
                                           {"a": "1", "b": "x"}))
    assert [(s.get("id"), s.text, s.get("default")) for s in out] == [("a", "1", None), ("b", "x", None)]


def test_merge_settings_xml_honours_a_value_attribute():
    out = ET.fromstring(merge_settings_xml(b'<settings><setting id="a" value="0" /></settings>', {"a": "1"}))
    assert [(s.get("id"), s.get("value"), s.text) for s in out] == [("a", "1", None)]


@pytest.mark.parametrize("existing", [None, b"<settings><broken", b""])
def test_merge_settings_xml_starts_a_new_file_for_a_missing_or_corrupt_one(existing):
    out = ET.fromstring(merge_settings_xml(existing, {"b": "Ελληνικά"}))
    assert out.tag == "settings" and out.get("version") == "2"
    assert [(s.get("id"), s.text) for s in out] == [("b", "Ελληνικά")]
