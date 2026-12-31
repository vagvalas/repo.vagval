"""Maintenance: clear cache / packages / thumbnails, and when the startup update check is due."""

import os
from glob import glob

import pytest
from helpers import LockingFS, make_profile

from vagval.core.fs import LocalFS
from vagval.core.maintenance import (
    REPO_CHECK_EVERY,
    clear_cache,
    clear_packages,
    clear_thumbnails,
    should_check_updates,
)

NOW = "2026-10-20T20:00:00"


def mk(root, *rels, data=b"12345"):
    for rel in rels:
        path = os.path.join(str(root), *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)


def remaining(root):
    return sorted(
        os.path.relpath(os.path.join(d, f), str(root)).replace(os.sep, "/")
        for d, _, files in os.walk(str(root))
        for f in files
    )


# ---- clear_cache -----------------------------------------------------------------------------------


def test_clear_cache_keeps_logs(tmp_path):
    mk(tmp_path, "temp/kodi.log", "temp/x/y.tmp")
    assert clear_cache(LocalFS(), str(tmp_path / "temp")) > 0
    assert (tmp_path / "temp" / "kodi.log").exists() and not (tmp_path / "temp" / "x").exists()


def test_clear_cache_returns_bytes_freed(tmp_path):
    mk(tmp_path, "temp/a.tmp", "temp/x/y.tmp", "temp/x/z/w.bin", data=b"0123456789")
    mk(tmp_path, "temp/kodi.log", "temp/kodi.old.log", data=b"log" * 100)
    assert clear_cache(LocalFS(), str(tmp_path / "temp")) == 30
    assert remaining(tmp_path / "temp") == ["kodi.log", "kodi.old.log"]
    assert (tmp_path / "temp").is_dir()


def test_clear_cache_keeps_logs_in_subfolders(tmp_path):
    mk(tmp_path, "temp/sub/crash.LOG", "temp/sub/junk.tmp", "temp/other/junk.tmp")
    clear_cache(LocalFS(), str(tmp_path / "temp"))
    assert remaining(tmp_path / "temp") == ["sub/crash.LOG"]
    assert not (tmp_path / "temp" / "other").exists()


def test_clear_cache_missing_folder(tmp_path):
    assert clear_cache(LocalFS(), str(tmp_path / "nothing")) == 0


def test_clear_cache_counts_only_what_went(tmp_path):
    mk(tmp_path, "temp/held.db", "temp/x/held2.db", "temp/x/free.tmp", data=b"0123456789")
    assert clear_cache(LockingFS({"held.db", "held2.db"}), str(tmp_path / "temp")) == 10
    assert remaining(tmp_path / "temp") == ["held.db", "x/held2.db"]


# ---- clear_packages --------------------------------------------------------------------------------


def test_clear_packages(tmp_path):
    home = make_profile(tmp_path / "h")
    mk(home, "addons/packages/plugin.video.seren-1.0.zip", data=b"0123456789")
    freed = clear_packages(LocalFS(), home)
    assert freed == len(b"PK old package") + 10
    assert os.path.isdir(os.path.join(home, "addons", "packages"))
    assert os.listdir(os.path.join(home, "addons", "packages")) == []
    assert os.path.exists(os.path.join(home, "addons", "plugin.video.seren", "addon.xml"))


def test_clear_packages_without_folder(tmp_path):
    assert clear_packages(LocalFS(), str(tmp_path)) == 0


# ---- clear_thumbnails ------------------------------------------------------------------------------


def test_clear_thumbnails(tmp_path):
    home = make_profile(tmp_path / "h")
    clear_thumbnails(LocalFS(), home)
    assert not glob(home + "/userdata/Thumbnails/*") and not glob(home + "/userdata/Database/Textures*.db")


def test_clear_thumbnails_takes_sidecars_and_nothing_else(tmp_path):
    home = make_profile(tmp_path / "h")
    mk(home, "userdata/Database/Textures13.db-journal", "userdata/Database/Textures13.db-wal", data=b"0123456789")
    mk(home, "userdata/Thumbnails/f/b.png", data=b"0123456789")
    freed = clear_thumbnails(LocalFS(), home)
    assert freed == len(b"texture cache") + len(b"jpeg") + 30
    assert sorted(os.listdir(os.path.join(home, "userdata", "Database"))) == ["Addons33.db", "MyVideos131.db"]
    assert os.path.isdir(os.path.join(home, "userdata", "Thumbnails"))
    assert os.listdir(os.path.join(home, "userdata", "Thumbnails")) == []


def test_clear_thumbnails_with_a_locked_texture_db(tmp_path):
    home = make_profile(tmp_path / "h")
    freed = clear_thumbnails(LockingFS({"Textures13.db"}), home)
    assert freed == len(b"jpeg")
    assert os.path.exists(os.path.join(home, "userdata", "Database", "Textures13.db"))


# ---- should_check_updates --------------------------------------------------------------------------


def test_should_check():
    assert should_check_updates("", NOW)
    assert not should_check_updates("2026-10-20T09:00:00", "2026-10-20T20:00:00")
    assert should_check_updates("2026-10-19T09:00:00", "2026-10-20T09:00:00")


@pytest.mark.parametrize(
    "last, now, due",
    [
        ("2026-10-19T20:00:00", NOW, True),  # exactly 24 h
        ("2026-10-19T20:00:01", NOW, False),
        ("garbage", NOW, True),
        ("2026-13-01T00:00:00", NOW, True),
        ("2026-10-21T09:00:00", NOW, True),  # in the future: the clock was changed
        ("2026-10-20T09:00:00.123456", NOW, False),
        ("2026-10-20T09:00:00Z", "2026-10-20T20:00:00+00:00", False),
        ("2026-10-20T09:00:00+00:00", NOW, True),  # one with a zone, one without: cannot compare
    ],
)
def test_should_check_edges(last, now, due):
    assert should_check_updates(last, now) is due


@pytest.mark.parametrize("last, due", [
    ("2026-10-20T14:00:00", True),  # exactly 6 h
    ("2026-10-20T14:00:01", False),
    ("", True),
])  # fmt: skip
def test_the_repositories_are_due_every_six_hours(last, due):
    assert should_check_updates(last, NOW, REPO_CHECK_EVERY) is due


def test_should_check_needs_a_valid_now():
    with pytest.raises(ValueError):
        should_check_updates("2026-10-20T09:00:00", "now")
