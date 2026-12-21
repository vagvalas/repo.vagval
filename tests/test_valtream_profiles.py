# -*- coding: utf-8 -*-
import json
import os

import pytest

from valtream_helpers import PASSWORD, SERVER, USER
from valtream.profiles import MAX_PROFILES, ProfileStore, TooMany


@pytest.fixture
def store(tmp_path):
    return ProfileStore(str(tmp_path / "profiles.json"))


def test_create_and_read(store):
    assert store.profiles() == []
    pid = store.create("Μπαμπάς", SERVER, USER, PASSWORD)
    p = store.get(pid)
    assert p["name"] == "Μπαμπάς" and p["server"] == SERVER and p["password"] == PASSWORD
    assert p["fmt"] == "ts" and p["filter"] == "" and p["hide_adult"] is True
    assert p["pin"] is None and not store.has_pin(pid)
    again = ProfileStore(store.path)
    assert [x["name"] for x in again.profiles()] == ["Μπαμπάς"]
    with pytest.raises(ValueError):
        store.create("   ", SERVER, USER, PASSWORD)


def test_at_most_nine(store):
    for n in range(MAX_PROFILES):
        store.create("P%d" % n, SERVER, USER, PASSWORD)
    with pytest.raises(TooMany):
        store.create("P10", SERVER, USER, PASSWORD)
    assert MAX_PROFILES == 9


def test_update_delete_and_ids_never_reused(store):
    a = store.create("A", SERVER, USER, PASSWORD)
    b = store.create("B", SERVER, USER, PASSWORD)
    store.update(b, name="Γιώργος", filter="GR", hide_adult=False, fmt="m3u8")
    p = store.get(b)
    assert (p["name"], p["filter"], p["hide_adult"], p["fmt"]) == ("Γιώργος", "GR", False, "m3u8")
    with pytest.raises(ValueError):
        store.update(b, nonsense=1)
    store.delete(b)
    assert store.get(b) is None
    c = store.create("C", SERVER, USER, PASSWORD)
    assert c not in (a, b)


def test_pin_is_hashed_and_checked(store):
    pid = store.create("Μαμά", SERVER, USER, PASSWORD)
    store.set_pin(pid, "1234")
    assert store.has_pin(pid)
    assert store.check_pin(pid, "1234") and not store.check_pin(pid, "0000")
    with open(store.path) as f:
        assert "1234" not in f.read()
    with pytest.raises(ValueError):
        store.set_pin(pid, "12a4")
    with pytest.raises(ValueError):
        store.set_pin(pid, "123")
    store.set_pin(pid, None)
    assert not store.has_pin(pid) and store.check_pin(pid, "")


def test_last_used(store):
    a = store.create("A", SERVER, USER, PASSWORD)
    b = store.create("B", SERVER, USER, PASSWORD)
    assert store.last() == a  # nothing chosen yet: the first
    store.set_last(b)
    assert ProfileStore(store.path).last() == b
    store.delete(b)
    assert store.last() == a
    store.delete(a)
    assert store.last() is None


def test_migrate_from_old_settings(store):
    old = {"server": SERVER, "username": USER, "password": PASSWORD, "stream_format": "1",
           "category_filter": "GR", "hide_adult": "false"}
    pid = store.migrate(old, default_name="Προφίλ 1")
    p = store.get(pid)
    assert (p["name"], p["server"], p["username"], p["password"]) == (USER, SERVER, USER, PASSWORD)
    assert (p["fmt"], p["filter"], p["hide_adult"]) == ("m3u8", "GR", False)
    assert store.migrate(old, default_name="x") is None  # only once
    empty = ProfileStore(store.path + "2")
    assert empty.migrate({"server": "", "username": "", "password": ""}, "x") is None
    link = ProfileStore(store.path + "3")
    pid = link.migrate({"server": SERVER + "/get.php?username=bob&password=pw", "username": "",
                        "password": ""}, default_name="Προφίλ 1")
    assert link.get(pid)["name"] == "bob"


def test_damaged_or_newer_file(store):
    with open(store.path, "w") as f:
        f.write("{broken")
    assert ProfileStore(store.path).profiles() == []
    with open(store.path, "w") as f:
        json.dump({"version": 1, "profiles": [{"id": "1", "name": "ok", "server": SERVER,
                                               "username": USER, "password": PASSWORD},
                                              {"id": 2, "name": "bad id"}, "junk"]}, f)
    s = ProfileStore(store.path)
    assert [p["id"] for p in s.profiles()] == ["1"]
    assert s.get("1")["fmt"] == "ts" and s.get("1")["hide_adult"] is True  # defaults filled in
    with open(store.path, "w") as f:
        json.dump({"version": 7, "profiles": []}, f)
    with pytest.raises(ValueError):
        ProfileStore(store.path).create("x", SERVER, USER, PASSWORD)
    assert os.path.exists(store.path)


def test_ids_skip_leftover_profile_folders(store, tmp_path):
    os.makedirs(str(tmp_path / "profiles" / "1"))
    assert store.create("New", SERVER, USER, PASSWORD) == "2"  # does not inherit profiles/1


def test_newer_file_set_last_is_skipped(store):
    with open(store.path, "w") as f:
        json.dump({"version": 7, "profiles": [{"id": "1", "name": "A"}]}, f)
    s = ProfileStore(store.path)
    s.set_last("1")  # no error, file untouched
    with open(store.path) as f:
        assert json.load(f)["version"] == 7
