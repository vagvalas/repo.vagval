import os
import sqlite3
from contextlib import closing

import pytest
from helpers import ADDONS_DB_SCHEMA

from vagval.core import addondb
from vagval.core.addondb import find_addons_db, mark_installed
from vagval.core.fs import LocalFS

NOW = "2026-10-20 10:00:00"


def addons_db(tmp_path, rows=(), name="Addons33.db"):
    """A Kodi Addons DB at tmp_path/name; rows are (addonID, enabled, origin)."""
    path = str(tmp_path / name)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(ADDONS_DB_SCHEMA)
        conn.executemany(
            "INSERT INTO installed (addonID, enabled, installDate, origin, disabledReason) VALUES (?, ?, ?, ?, ?)",
            [(addon, enabled, "2020-01-01 00:00:00", origin, 0 if enabled else 1) for addon, enabled, origin in rows],
        )
        conn.commit()
    return path


def rows(db):
    """addonID -> (enabled, origin)"""
    with closing(sqlite3.connect(db)) as conn:
        return {a: (e, o) for a, e, o in conn.execute("SELECT addonID, enabled, origin FROM installed")}


def row(db, addon):
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(
            "SELECT enabled, installDate, origin, disabledReason FROM installed WHERE addonID = ?", (addon,)
        ).fetchone()


def touch(tmp_path, *names):
    for name in names:
        (tmp_path / name).write_bytes(b"")


# ---- mark_installed --------------------------------------------------------------------------------


def test_mark_installed_enables_and_sets_origin(tmp_path):
    db = addons_db(tmp_path, rows=[("plugin.video.seren", 0, "")])
    mark_installed(db, ["plugin.video.seren", "skin.x"], {"skin.x": "repository.xbmc.org"}, NOW)
    assert rows(db) == {"plugin.video.seren": (1, ""), "skin.x": (1, "repository.xbmc.org")}


def test_new_rows_get_the_install_date(tmp_path):
    db = addons_db(tmp_path)
    mark_installed(db, ["skin.x"], {}, NOW)
    assert row(db, "skin.x") == (1, NOW, "", 0)


def test_existing_rows_keep_their_date_and_origin_and_lose_the_disabled_reason(tmp_path):
    db = addons_db(tmp_path, rows=[("plugin.video.seren", 0, "repository.vagval")])
    mark_installed(db, ["plugin.video.seren"], {"plugin.video.seren": ""}, NOW)
    assert row(db, "plugin.video.seren") == (1, "2020-01-01 00:00:00", "repository.vagval", 0)


def test_origin_replaces_the_existing_one(tmp_path):
    db = addons_db(tmp_path, rows=[("plugin.video.seren", 1, "")])
    mark_installed(db, ["plugin.video.seren"], {"plugin.video.seren": "repository.vagval"}, NOW)
    assert rows(db) == {"plugin.video.seren": (1, "repository.vagval")}


def test_rows_not_listed_are_left_alone(tmp_path):
    db = addons_db(tmp_path, rows=[("plugin.video.mine", 0, "repository.other")])
    mark_installed(db, ["skin.x"], {"plugin.video.mine": "repository.vagval"}, NOW)
    assert rows(db) == {"plugin.video.mine": (0, "repository.other"), "skin.x": (1, "")}


def test_mark_installed_writes_everything_or_nothing(tmp_path):
    db = addons_db(tmp_path)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            "CREATE TRIGGER no_bad BEFORE INSERT ON installed WHEN NEW.addonID = 'bad' "
            "BEGIN SELECT RAISE(ABORT, 'refused'); END"
        )
        conn.commit()
    with pytest.raises(sqlite3.Error):
        mark_installed(db, ["good", "bad"], {}, NOW)
    assert rows(db) == {}


def test_mark_installed_without_a_database_raises_and_creates_nothing(tmp_path):
    db = str(tmp_path / "Addons33.db")
    with pytest.raises(sqlite3.Error):
        mark_installed(db, ["skin.x"], {}, NOW)
    assert not os.path.exists(db)


def test_mark_installed_on_a_file_that_is_not_an_addons_db_raises(tmp_path):
    db = tmp_path / "Addons33.db"
    db.write_bytes(b"not a database at all, just some bytes" * 4)
    with pytest.raises(sqlite3.Error):
        mark_installed(str(db), ["skin.x"], {}, NOW)


def test_mark_installed_waits_for_a_lock_and_closes_its_connection(tmp_path, monkeypatch):
    db = addons_db(tmp_path)
    opened = []

    class Tracked(sqlite3.Connection):
        closed = False

        def close(self):
            self.closed = True
            super().close()

    real_connect = sqlite3.connect

    def connect(*args, **kwargs):
        opened.append(kwargs.get("timeout"))
        kwargs["factory"] = Tracked
        conn = real_connect(*args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(addondb.sqlite3, "connect", connect)
    mark_installed(db, ["skin.x"], {}, NOW)
    monkeypatch.undo()
    assert opened[0] == 10 and opened[1].closed and len(opened) == 2


# ---- find_addons_db --------------------------------------------------------------------------------


def test_find_addons_db_picks_highest(tmp_path):
    touch(tmp_path, "Addons27.db", "Addons33.db")
    assert find_addons_db(LocalFS(), str(tmp_path)).endswith("Addons33.db")


def test_find_addons_db_compares_numbers_not_text(tmp_path):
    touch(tmp_path, "Addons9.db", "Addons33.db", "Addons100.db")
    assert find_addons_db(LocalFS(), str(tmp_path)) == os.path.join(str(tmp_path), "Addons100.db")


def test_find_addons_db_ignores_other_files(tmp_path):
    touch(tmp_path, "Addons33.db-journal", "Addons.db", "MyAddons40.db", "Addons40.db.bak", "Textures13.db")
    (tmp_path / "Addons50.db").mkdir()
    assert find_addons_db(LocalFS(), str(tmp_path)) is None


def test_find_addons_db_in_a_missing_folder_is_none(tmp_path):
    assert find_addons_db(LocalFS(), str(tmp_path / "Database")) is None
