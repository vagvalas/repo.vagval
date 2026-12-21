# -*- coding: utf-8 -*-
import base64
import json
import time

from valtream_helpers import PASSWORD, USER
from valtream import views


def tr(sid):
    return {32040: "Season %d", 32043: "Episode %d", 32317: "Profile: %s"}.get(sid, "S%d" % sid)


def b64(t):
    return base64.b64encode(t.encode("utf-8")).decode("ascii")


CHANNELS = [
    {"id": "101", "name": "ΕΡΤ1 HD", "icon": "http://logo/1.png", "epg_id": "ert1.gr",
     "category_id": "5", "archive": True, "archive_days": 3, "num": 1},
    {"id": "102", "name": "Plain", "icon": "", "epg_id": "", "category_id": "5",
     "archive": False, "archive_days": 0, "num": 2},
]


def all_routes(items):
    for it in items:
        yield it["route"]
        for _label, _action, route in it["context"]:
            yield route


def test_main_menu_without_and_with_credentials():
    assert [i["route"] for i in views.main_menu(tr, False)] == [{"m": "prof_add"}, {"m": "settings"}]
    with_profile = [i["route"].get("m") for i in views.main_menu(tr, True, member_name="Μαμά")]
    assert with_profile[-2:] == ["who", "settings"]
    routes = [i["route"].get("m") for i in views.main_menu(tr, True)]
    assert routes == ["my", "my", "my", "cats", "cats", "cats", "cu", "search", "guide",
                      "account", "settings"]
    assert [i["route"].get("k") for i in views.main_menu(tr, True)][:3] == ["live", "vod", "series"]


def test_channels_now_playing_and_context():
    now = 10000
    np = {"101": [{"title": b64("Ειδήσεις"), "description": b64("Τα νέα"),
                   "start_timestamp": "9000", "stop_timestamp": "12600"},
                  {"title": b64("Ταινία"), "start_timestamp": "12600",
                   "stop_timestamp": "18000"}]}
    items = views.channels(tr, CHANNELS, np, now=now, to_local=time.gmtime)
    ert, plain = items
    assert "Ειδήσεις" in ert["label"] and ert["label"].startswith("ΕΡΤ1 HD")
    assert "02:30-03:30" in ert["info"]["plot"] and "Ταινία" in ert["info"]["plot"]
    assert ert["playable"] and not ert["folder"]
    assert ert["route"] == {"m": "play", "k": "live", "id": "101"}
    assert [c[2]["m"] for c in ert["context"]] == ["epg", "cudays"]
    assert ert["context"][1][2]["ad"] == "3"
    assert plain["label"] == "Plain" and [c[2]["m"] for c in plain["context"]] == ["epg"]
    assert plain["art"]["icon"] == "DefaultTVShows.png"


def test_catchup_channels_only_archive():
    items = views.catchup_channels(tr, CHANNELS)
    assert [i["route"]["id"] for i in items] == ["101"]


def test_categories_recent_only_for_vod_and_series():
    cats = [{"id": "1", "name": "A"}]
    assert [i["route"]["c"] for i in views.categories(tr, "live", cats)] == ["1"]
    assert [i["route"]["c"] for i in views.categories(tr, "vod", cats)] == ["recent", "1"]


def test_day_labels():
    now = 10 * 86400 + 3600
    g = time.gmtime
    assert views.day_label(tr, "1970-01-11", now, g) == "S32041"
    assert views.day_label(tr, "1970-01-10", now, g) == "S32042"
    # 1970-01-05 was a Monday
    assert views.day_label(tr, "1970-01-05", now, g) == "S32050 05/01"


def test_catchup_programmes_route():
    p = {"title": "Show", "desc": "d", "start": 3600, "end": 7200,
         "start_local": "1970-01-01 03:00:00", "has_archive": True}
    it = views.catchup_programmes(tr, "101", [p], to_local=time.gmtime)[0]
    assert it["label"] == "01:00  Show"
    assert it["route"] == {"m": "play", "k": "ts", "id": "101", "st": "1970-01-01 03:00:00",
                           "d": "60"}
    assert it["playable"]


def test_movies_series_seasons_episodes():
    mv = views.movies(tr, [{"id": "5", "name": "Film", "icon": "", "rating": 7.0, "added": 0,
                            "category_id": "9", "ext": "mkv", "year": 2020}])[0]
    assert mv["route"] == {"m": "play", "k": "vod", "id": "5", "x": "mkv"}
    assert mv["info"]["year"] == 2020 and mv["info"]["mediatype"] == "movie"
    data = {"info": {"name": "Show", "plot": "P", "icon": "c.jpg", "backdrop": "b.jpg"},
            "seasons": [{"num": 1, "name": "", "icon": "", "episodes": [
                {"id": "11", "num": 1, "title": "", "ext": "mp4", "season": 1, "plot": "",
                 "icon": "", "duration": 60, "rating": None, "aired": ""}]}]}
    se = views.seasons(tr, "77", data)[0]
    assert se["label"] == "Season 1" and se["route"] == {"m": "episodes", "s": "77", "n": "1"}
    assert se["art"]["fanart"] == "b.jpg"
    ep = views.episodes(tr, data, 1)[0]
    assert ep["label"] == "01. Episode 1"
    assert ep["route"] == {"m": "play", "k": "ep", "id": "11", "x": "mp4"}
    assert ep["info"]["tvshowtitle"] == "Show" and ep["info"]["episode"] == 1
    assert views.episodes(tr, data, 9) == []


def test_routes_never_hold_credentials():
    data = {"info": {"name": "S"}, "seasons": [{"num": 1, "name": "", "icon": "", "episodes": [
        {"id": "11", "num": 1, "title": "t", "ext": "mp4", "season": 1}]}]}
    items = (views.main_menu(tr, True) + views.channels(tr, CHANNELS)
             + views.catchup_channels(tr, CHANNELS) + views.search_menu(tr)
             + views.guide_menu(tr, True) + views.guide_menu(tr, False)
             + views.seasons(tr, "1", data) + views.episodes(tr, data, 1))
    blob = json.dumps(list(all_routes(items)))
    assert PASSWORD not in blob and USER not in blob
    assert "password" not in blob and "username" not in blob


def test_account_and_programme_text():
    acc = {"status": "Active", "exp_date": 86400 * 365, "active_cons": 1,
           "max_connections": 2, "is_trial": False, "timezone": "Europe/Athens"}
    text = views.account_text(tr, acc, to_local=time.gmtime)
    assert "01/01/1971" in text and "1 / 2" in text and "Europe/Athens" in text
    assert "S32062" in views.account_text(tr, dict(acc, exp_date=None))
    listings = [{"title": b64("Past"), "start_timestamp": 0, "stop_timestamp": 60},
                {"title": b64("Soon"), "description": b64("x"), "start_timestamp": 7200,
                 "stop_timestamp": 9000}]
    text = views.programme_text(tr, listings, now=3600, to_local=time.gmtime)
    assert "Soon" in text and "Past" not in text and "02:00-02:30" in text
    assert views.programme_text(tr, [], now=1) == "S32035"
    assert "S32080" in views.movie_text(tr, {"plot": "p", "genre": "g"})


def test_view_kind_of_every_screen():
    cases = {"": "menu", "m=cats&k=live": "categories", "m=live&c=1": "channels",
             "m=vod&c=recent": "movies", "m=series&c=2": "tvshows", "m=seasons&s=1": "seasons",
             "m=episodes&s=1&n=1": "episodes", "m=cu": "channels", "m=cudays&id=1": "menu",
             "m=cuday&id=1&day=x": "programmes", "m=search": "menu",
             "m=search&k=vod&q=x": "movies", "m=search&k=live&q=x": "channels",
             "m=guide": "menu", "m=my&k=vod": "menu", "m=mylist&k=series&l=1": "tvshows",
             "m=mylist&k=live&l=1": "channels", "m=unknown": "menu",
             "m=views": "menu", "m=viewpick&v=episodes": "episodes", "m=viewpick&v=bad": "menu"}
    from urllib.parse import parse_qsl
    for query, kind in cases.items():
        assert views.view_kind(dict(parse_qsl(query))) == kind, query
    assert set(cases.values()) <= set(views.VIEW_KINDS)
