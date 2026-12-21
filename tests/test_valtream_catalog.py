# -*- coding: utf-8 -*-
import base64
import json
import os
import time

import pytest

import valtream_helpers  # noqa: F401  (sys.path)
from valtream import catalog, epg
from valtream.cache import FileCache


# ---- category filter -----------------------------------------------------------------------

def test_parse_filter():
    assert catalog.parse_filter("") == []
    assert catalog.parse_filter(None) == []
    assert catalog.parse_filter(" GR, Greek ,, Ελληνικά ") == ["gr", "greek", "ελληνικα"]


@pytest.mark.parametrize("name,words,keep", [
    ("GR | News", ["gr"], True),
    ("|GR| Cinema", ["gr"], True),
    ("Greece Sports", ["gr"], True),
    ("MONTENEGRO", ["gr"], False),
    ("Hungary", ["gr"], False),
    ("ΕΛΛΗΝΙΚΑ ΚΑΝΑΛΙΑ", ["ελληνικα"], True),
    ("Ελληνικά Κανάλια", ["ελληνικα"], True),
    ("UK | Sport", ["gr", "uk"], True),
    ("DE | Kino", ["gr", "uk"], False),
    ("Anything", [], True),
])
def test_keep_category_words(name, words, keep):
    assert catalog.keep_category(name, words, hide_adult=False) is keep


@pytest.mark.parametrize("name", ["XXX Adult", "FOR ADULTS", "GR | 18+", "+18 Movies",
                                  "Porno HD", "Ερωτικές Ταινίες", "ΕΝΗΛΙΚΩΝ"])
def test_adult_categories_hidden(name):
    assert catalog.is_adult(name)
    assert catalog.keep_category(name, [], hide_adult=True) is False
    assert catalog.keep_category(name, [], hide_adult=False) is True


@pytest.mark.parametrize("name", ["GR | News", "Sussex Cricket", "Documentaries", "Kids"])
def test_normal_categories_not_adult(name):
    assert not catalog.is_adult(name)


def test_visible_categories_and_items():
    cats = [{"id": "1", "name": "GR | News"}, {"id": "2", "name": "XXX"},
            {"id": "3", "name": "UK | Sport"}]
    visible = catalog.visible_categories(cats, ["gr"], True)
    assert [c["id"] for c in visible] == ["1"]
    items = [{"id": "a", "category_id": "1"}, {"id": "b", "category_id": "2"},
             {"id": "c", "category_id": "3"}, {"id": "d", "category_id": "9"}]
    assert [i["id"] for i in catalog.visible_items(items, visible)] == ["a"]


def test_search_folds_case_and_accents():
    items = [{"name": "ΕΡΤ1 HD"}, {"name": "Ερτ Νews"}, {"name": "Star Channel"},
             {"name": "Ο Νονός"}]
    assert [i["name"] for i in catalog.search(items, "ερτ")] == ["ΕΡΤ1 HD", "Ερτ Νews"]
    assert [i["name"] for i in catalog.search(items, "νονος")] == ["Ο Νονός"]
    assert catalog.search(items, "  ") == []


# ---- EPG ------------------------------------------------------------------------------------

def b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def listing(title, start, end, archive=1, start_local=None):
    return {"title": b64(title), "description": b64("About " + title),
            "start_timestamp": str(start), "stop_timestamp": str(end),
            "start": start_local or time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(start)),
            "end": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(end)),
            "has_archive": archive}


def test_decode_listing():
    d = epg.decode_listing(listing("Ειδήσεις", 1000, 4600))
    assert d["title"] == "Ειδήσεις" and d["desc"] == "About Ειδήσεις"
    assert d["start"] == 1000 and d["end"] == 4600 and d["has_archive"] is True
    assert d["start_local"] == "1970-01-01 00:16:40"
    plain = epg.decode_listing({"title": "Not base64!", "start_timestamp": 5,
                                "stop_timestamp": 65})
    assert plain["title"] == "Not base64!" and plain["desc"] == ""
    assert epg.minutes(plain) == 1


def test_now_next():
    raw = [listing("B", 2000, 3000), listing("A", 1000, 2000), listing("C", 3000, 4000)]
    cur, nxt = epg.now_next(raw, now=2500)
    assert cur["title"] == "B" and nxt["title"] == "C"
    cur, nxt = epg.now_next(raw, now=500)
    assert cur is None and nxt["title"] == "A"
    assert epg.now_next([], now=1) == (None, None)


def test_catchup_days_groups_past_archived_programmes():
    day = 86400
    now = 10 * day + 12 * 3600  # day 10, 12:00 UTC
    raw = [
        listing("Too old", 6 * day, 6 * day + 3600),
        listing("Yesterday late", 9 * day + 23 * 3600, 10 * day + 1800),  # crosses midnight
        listing("Today morning", 10 * day + 8 * 3600, 10 * day + 9 * 3600),
        listing("No archive", 10 * day + 9 * 3600, 10 * day + 10 * 3600, archive=0),
        listing("Today late morning", 10 * day + 10 * 3600, 10 * day + 11 * 3600),
        listing("Running now", 10 * day + 11 * 3600, 10 * day + 13 * 3600),
        listing("Future", 10 * day + 13 * 3600, 10 * day + 14 * 3600),
    ]
    days = epg.catchup_days(raw, now=now, archive_days=3, to_local=time.gmtime)
    assert [d for d, _ in days] == ["1970-01-11", "1970-01-10"]
    today = [p["title"] for p in days[0][1]]
    assert today == ["Today late morning", "Today morning"]
    assert [p["title"] for p in days[1][1]] == ["Yesterday late"]


# ---- cache ----------------------------------------------------------------------------------

def test_cache_roundtrip_and_ttl(tmp_path):
    clock = [1000.0]
    c = FileCache(str(tmp_path / "acc"), clock=lambda: clock[0])
    assert c.get("live:cats", 60) is None
    c.put("live:cats", [{"id": "1", "name": "Ελληνικά"}])
    assert c.get("live:cats", 60) == [{"id": "1", "name": "Ελληνικά"}]
    clock[0] += 61
    assert c.get("live:cats", 60) is None


def test_cache_corrupt_is_miss(tmp_path):
    c = FileCache(str(tmp_path))
    c.put("k", {"a": 1})
    for name in os.listdir(str(tmp_path)):
        with open(os.path.join(str(tmp_path), name), "w") as f:
            f.write("{not json")
    assert c.get("k", 3600) is None
    with open(c.path_for("old"), "w") as f:
        json.dump([1, 2, 3], f)  # an older/foreign format
    assert c.get("old", 3600) is None


def test_cache_keys_are_safe_filenames_and_clear(tmp_path):
    c = FileCache(str(tmp_path / "x"))
    c.put("get_live_streams:cat/../../evil", 1)
    c.put("a" * 300, 2)
    names = os.listdir(str(tmp_path / "x"))
    assert all("/" not in n and ".." not in n and len(n) < 120 for n in names)
    assert c.get("a" * 300, 60) == 2
    c.clear()
    assert not os.path.exists(str(tmp_path / "x"))
