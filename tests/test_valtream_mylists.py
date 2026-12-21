# -*- coding: utf-8 -*-
import json
import os

import pytest

import valtream_helpers  # noqa: F401  (sys.path)
from valtream.mylists import ListStore, ReadOnly

CH1 = {"id": "101", "name": "ΕΡΤ1 HD", "icon": "", "epg_id": "ert1.gr", "category_id": "1",
       "archive": True, "archive_days": 3, "num": 1}
CH2 = {"id": "102", "name": "ΕΡΤ News", "icon": "", "epg_id": "", "category_id": "1",
       "archive": False, "archive_days": 0, "num": 2}
CH3 = dict(CH2, id="103", name="Βουλή TV")


@pytest.fixture
def store(tmp_path):
    (tmp_path / "lists").mkdir()
    return ListStore(str(tmp_path / "lists" / "acc.json"), default_name="Αγαπημένα")


def test_default_list_shown_but_not_written_until_used(store, tmp_path):
    lists = store.lists("live")
    assert [(l["name"], l["count"]) for l in lists] == [("Αγαπημένα", 0)]
    assert store.lists("live")[0]["id"] == lists[0]["id"]
    assert store.lists("vod")[0]["name"] == "Αγαπημένα"
    assert not os.path.exists(str(tmp_path / "lists" / "acc.json"))  # reading never writes
    store.add("live", lists[0]["id"], CH1)
    assert os.path.exists(str(tmp_path / "lists" / "acc.json"))
    assert ListStore(store.path, "x").lists("live")[0] == {"id": "1", "name": "Αγαπημένα",
                                                           "count": 1}


def test_create_rename_delete(store):
    fav = store.lists("live")[0]["id"]
    news = store.create("live", "  Ειδήσεις ")
    assert news != fav
    assert [l["name"] for l in store.lists("live")] == ["Αγαπημένα", "Ειδήσεις"]
    store.rename("live", news, "News")
    assert store.get("live", news)["name"] == "News"
    store.delete("live", news)
    assert [l["name"] for l in store.lists("live")] == ["Αγαπημένα"]
    assert store.get("live", news) is None
    with pytest.raises(ValueError):
        store.create("live", "   ")


def test_deleting_the_last_list_brings_back_the_default(store):
    only = store.lists("series")[0]["id"]
    store.delete("series", only)
    assert [l["name"] for l in store.lists("series")] == ["Αγαπημένα"]


def test_add_remove_and_no_duplicates(store):
    fav = store.lists("live")[0]["id"]
    assert store.add("live", fav, CH1) is True
    assert store.add("live", fav, dict(CH1, name="renamed")) is False
    assert store.add("live", fav, CH2) is True
    assert [i["id"] for i in store.items("live", fav)] == ["101", "102"]
    assert store.lists("live")[0]["count"] == 2
    store.remove("live", fav, "101")
    assert [i["id"] for i in store.items("live", fav)] == ["102"]
    assert store.items("live", "nope") == []
    assert store.add("live", "nope", CH1) is False


def test_move_up_and_down(store):
    fav = store.lists("live")[0]["id"]
    for ch in (CH1, CH2, CH3):
        store.add("live", fav, ch)
    store.move("live", fav, "103", -1)
    assert [i["id"] for i in store.items("live", fav)] == ["101", "103", "102"]
    store.move("live", fav, "101", -1)  # already first
    store.move("live", fav, "102", 1)   # already last
    assert [i["id"] for i in store.items("live", fav)] == ["101", "103", "102"]
    store.move("live", fav, "101", 1)
    assert [i["id"] for i in store.items("live", fav)] == ["103", "101", "102"]


def test_channel_groups_for_the_guide(store):
    fav = store.lists("live")[0]["id"]
    sport = store.create("live", "Sport; HD")
    store.add("live", fav, CH1)
    store.add("live", sport, CH1)
    store.add("live", sport, CH2)
    groups = store.channel_groups()
    assert groups["101"] == ["Αγαπημένα", "Sport; HD"]
    assert groups["102"] == ["Sport; HD"]
    assert store.list_channels() == [CH1, CH2]  # each channel once, in list order


def test_persists_and_survives_damage(store, tmp_path):
    fav = store.lists("vod")[0]["id"]
    store.add("vod", fav, {"id": "501", "name": "Film", "ext": "mkv"})
    again = ListStore(store.path, default_name="Favourites")
    assert again.items("vod", fav)[0]["ext"] == "mkv"
    with open(store.path, "w") as f:
        f.write("{broken")
    broken = ListStore(store.path, default_name="Favourites")
    assert [l["name"] for l in broken.lists("vod")] == ["Favourites"]
    with open(store.path, "w") as f:
        json.dump({"version": 1, "live": "not a list"}, f)
    assert ListStore(store.path, default_name="F").lists("live")[0]["name"] == "F"


def test_bad_items_are_dropped_not_the_whole_list(store):
    with open(store.path, "w") as f:
        json.dump({"version": 1, "vod": [{"id": "1", "name": "Mine", "items": [
            {"id": "501", "name": "ok"}, {"id": 7, "name": "bad id"}, "junk"]}]}, f)
    s = ListStore(store.path, "F")
    assert [i["id"] for i in s.items("vod", "1")] == ["501"]


def test_file_from_a_newer_version_is_read_only_and_kept(store):
    future = {"version": 2, "episodes": [{"id": "1"}], "live": [
        {"id": "1", "name": "Mine", "items": [CH1]}]}
    with open(store.path, "w") as f:
        json.dump(future, f)
    s = ListStore(store.path, "F")
    assert [i["id"] for i in s.items("live", "1")] == ["101"]
    with pytest.raises(ReadOnly):
        s.add("live", "1", CH2)
    with open(store.path) as f:
        assert json.load(f) == future


def test_unknown_keys_survive_a_save(store):
    with open(store.path, "w") as f:
        json.dump({"version": 1, "note": {"keep": True}, "live": []}, f)
    s = ListStore(store.path, "F")
    s.create("live", "News")
    with open(store.path) as f:
        assert json.load(f)["note"] == {"keep": True}


def test_list_ids_are_never_reused(store):
    fav = store.lists("live")[0]["id"]
    a = store.create("live", "A")
    store.delete("live", a)
    b = store.create("live", "B")
    assert len({fav, a, b}) == 3
    store.delete("live", fav)
    store.delete("live", b)
    again = store.lists("live")[0]  # the default comes back with a fresh id
    assert again["name"] == "Αγαπημένα" and again["id"] not in (fav, a, b)
    assert ListStore(store.path, "x").create("live", "C") not in (fav, a, b, again["id"])


def test_changes_from_another_process_are_not_undone(store):
    fav = store.lists("live")[0]["id"]
    store.add("live", fav, CH1)
    other = ListStore(store.path, "x")
    other.lists("live")              # loaded before the first store changes again
    store.add("live", fav, CH2)
    other.add("live", fav, CH3)      # re-reads before changing
    assert [i["id"] for i in ListStore(store.path, "x").items("live", fav)] == [
        "101", "102", "103"]
