# -*- coding: utf-8 -*-
import pytest

from valtream_helpers import PASSWORD, SERVER, USER, FakeFetch, jbody
from valtream import xtream
from valtream.xtream import Credentials, XtreamClient, XtreamError, normalize_server

LOGIN_OK = {
    "user_info": {"username": USER, "password": PASSWORD, "auth": 1, "status": "Active",
                  "exp_date": "1798761600", "is_trial": "0", "active_cons": "1",
                  "max_connections": "2", "allowed_output_formats": ["m3u8", "ts"]},
    "server_info": {"url": "fake.example", "port": "8080", "https_port": "8443",
                    "server_protocol": "http", "timezone": "Europe/Athens",
                    "timestamp_now": 1766300000, "time_now": "2026-12-21 10:00:00"},
}


def creds():
    return Credentials(SERVER, USER, PASSWORD)


def client(routes):
    fetch = FakeFetch(routes)
    return XtreamClient(creds(), fetch, user_agent="UA/1"), fetch


# ---- server field --------------------------------------------------------------------------

@pytest.mark.parametrize("text,base", [
    ("fake.example:8080", "http://fake.example:8080"),
    ("fake.example:8080/", "http://fake.example:8080"),
    ("  http://fake.example:8080  ", "http://fake.example:8080"),
    ("HTTP://fake.example:8080/", "http://fake.example:8080"),
    ("https://fake.example", "https://fake.example"),
    ("http://fake.example:8080/player_api.php", "http://fake.example:8080"),
    ("http://fake.example:8080/xmltv.php?username=a&password=b", "http://fake.example:8080"),
])
def test_normalize_server_variants(text, base):
    assert normalize_server(text)[0] == base


def test_normalize_server_takes_login_from_pasted_link():
    base, user, pw = normalize_server(
        "http://fake.example:8080/get.php?username=bob&password=p%40ss&type=m3u_plus&output=ts")
    assert (base, user, pw) == ("http://fake.example:8080", "bob", "p@ss")


def test_normalize_server_drops_userinfo_and_rejects_other_schemes():
    assert normalize_server("http://x:y@fake.example:8080")[0] == "http://fake.example:8080"
    assert normalize_server("")[0] == ""
    with pytest.raises(XtreamError):
        normalize_server("rtmp://fake.example")


def test_credentials_fill_from_link_only_when_fields_empty():
    link = "fake.example:8080/get.php?username=bob&password=pw"
    c = Credentials(link, "", "")
    assert (c.base, c.username, c.password) == ("http://fake.example:8080", "bob", "pw")
    c = Credentials(link, " alice ", "own")
    assert (c.username, c.password) == ("alice", "own")
    assert c.complete()
    assert not Credentials("", "a", "b").complete()


def test_account_key_has_no_password_and_changes_with_user():
    a = Credentials(SERVER, USER, PASSWORD).account_key()
    b = Credentials(SERVER, USER, "other").account_key()
    c = Credentials(SERVER, "someone", PASSWORD).account_key()
    assert a == b and a != c
    assert PASSWORD not in a and USER not in a


# ---- login ---------------------------------------------------------------------------------

def test_login_ok_and_fields():
    cl, fetch = client({None: (200, jbody(LOGIN_OK))})
    info = cl.login()
    assert info["status"] == "Active"
    assert info["exp_date"] == 1798761600
    assert info["active_cons"] == 1 and info["max_connections"] == 2
    assert info["timezone"] == "Europe/Athens"
    assert info["is_trial"] is False
    url, headers, timeout = fetch.calls[0]
    assert url.startswith(SERVER + "/player_api.php?")
    assert headers["User-Agent"] == "UA/1"
    assert "gzip" in headers["Accept-Encoding"]
    assert timeout == 20
    assert fetch.last_query()["username"] == [USER]
    assert fetch.last_query()["password"] == [PASSWORD]


@pytest.mark.parametrize("route,kind", [
    ((200, jbody({"user_info": {"auth": 0}})), "auth"),
    ((200, jbody({"user_info": {"auth": "0"}})), "auth"),
    ((401, b""), "auth"),
    ((403, b"Forbidden"), "auth"),
    ((200, b""), "auth"),
    ((200, b"<html><body>nginx</body></html>"), "bad_response"),
    ((200, jbody([])), "auth"),
    ((500, b"oops"), "network"),
    ((200, jbody({"user_info": {"auth": 1, "status": "Expired"}})), "expired"),
    ((200, jbody({"user_info": {"auth": 1, "status": "Banned"}})), "expired"),
])
def test_login_failures(route, kind):
    cl, _ = client({None: route})
    with pytest.raises(XtreamError) as err:
        cl.login()
    assert err.value.kind == kind


def test_network_error_from_fetch_is_xtream_error():
    def boom(url, headers, timeout):
        raise OSError("connection refused to " + url)

    cl = XtreamClient(creds(), boom)
    with pytest.raises(XtreamError) as err:
        cl.login()
    assert err.value.kind == "network"
    assert PASSWORD not in str(err.value)


def test_error_messages_have_no_password():
    for route in [(200, b"<html>" + PASSWORD.encode() + b"</html>"), (500, PASSWORD.encode())]:
        cl, _ = client({None: route})
        with pytest.raises(XtreamError) as err:
            cl.login()
        assert PASSWORD not in str(err.value)


def test_gzip_body():
    cl, _ = client({None: (200, jbody(LOGIN_OK, gz=True), {"Content-Encoding": "gzip"})})
    assert cl.login()["status"] == "Active"
    # gzip magic without the header still works
    cl, _ = client({None: (200, jbody(LOGIN_OK, gz=True))})
    assert cl.login()["status"] == "Active"


# ---- lists ---------------------------------------------------------------------------------

def test_lists_parse():
    cats = [{"category_id": "5", "category_name": "GR | News", "parent_id": 0},
            {"category_id": 6, "category_name": "UK | Sport", "parent_id": 0}]
    live = [{"num": 1, "name": "ΕΡΤ1 HD", "stream_type": "live", "stream_id": 101,
             "stream_icon": "http://logo/ert1.png", "epg_channel_id": "ert1.gr",
             "category_id": "5", "tv_archive": 1, "tv_archive_duration": "3"},
            {"num": 2, "name": "No EPG", "stream_id": "102", "stream_icon": "",
             "epg_channel_id": None, "category_id": "5", "tv_archive": 0,
             "tv_archive_duration": 0}]
    vod = [{"num": 1, "name": "Film (2024)", "stream_id": 501, "stream_icon": "p.jpg",
            "rating": "7.4", "added": "1700000000", "category_id": "9",
            "container_extension": "mkv"},
           {"num": 2, "name": "Broken", "stream_id": 502, "rating": "", "added": None,
            "category_id": "9", "container_extension": None}]
    series = [{"num": 1, "name": "Show", "series_id": 77, "cover": "c.jpg", "plot": "P",
               "genre": "Drama", "rating": "8", "releaseDate": "2020-01-02",
               "backdrop_path": ["b.jpg"], "category_id": "3"}]
    cl, fetch = client({
        "get_live_categories": (200, jbody(cats)),
        "get_live_streams:5": (200, jbody(live)),
        "get_vod_streams": (200, jbody(vod)),
        "get_series": (200, jbody({"0": series[0]})),  # some panels send a dict
        "get_vod_categories": (200, b""),
    })
    assert cl.live_categories() == [{"id": "5", "name": "GR | News"},
                                    {"id": "6", "name": "UK | Sport"}]
    ch = cl.live_streams("5")
    assert fetch.last_query()["category_id"] == ["5"]
    assert ch[0] == {"id": "101", "name": "ΕΡΤ1 HD", "icon": "http://logo/ert1.png",
                     "epg_id": "ert1.gr", "category_id": "5", "archive": True,
                     "archive_days": 3, "num": 1}
    assert ch[1]["archive"] is False and ch[1]["epg_id"] == "" and ch[1]["archive_days"] == 0
    mv = cl.vod_streams()
    assert "category_id" not in fetch.last_query()
    assert mv[0]["id"] == "501" and mv[0]["ext"] == "mkv" and mv[0]["rating"] == 7.4
    assert mv[0]["added"] == 1700000000
    assert mv[1]["ext"] == "mp4" and mv[1]["rating"] is None and mv[1]["added"] == 0
    sr = cl.series()
    assert sr[0]["id"] == "77" and sr[0]["year"] == 2020 and sr[0]["backdrop"] == "b.jpg"
    assert cl.vod_categories() == []


def test_vod_info():
    body = {"info": {"plot": "About", "genre": "Comedy", "cast": "A, B", "director": "D",
                     "releasedate": "2023-05-01", "duration_secs": 5400, "rating": "6.5",
                     "movie_image": "m.jpg", "backdrop_path": ["bd.jpg"],
                     "youtube_trailer": "abc"},
            "movie_data": {"stream_id": 501, "name": "Film", "container_extension": "avi"}}
    cl, fetch = client({"get_vod_info": (200, jbody(body))})
    info = cl.vod_info("501")
    assert fetch.last_query()["vod_id"] == ["501"]
    assert info["plot"] == "About" and info["year"] == 2023 and info["duration"] == 5400
    assert info["ext"] == "avi" and info["backdrop"] == "bd.jpg" and info["rating"] == 6.5
    # an empty info answer (common for missing items) is not an error
    cl, _ = client({"get_vod_info": (200, jbody({"info": [], "movie_data": {}}))})
    assert cl.vod_info("1")["plot"] == ""


def _ep(eid, num, season=None, ext="mp4"):
    e = {"id": str(eid), "episode_num": num, "title": "E%s" % num, "container_extension": ext,
         "info": {"plot": "p", "duration_secs": "2700", "movie_image": "i.jpg"}}
    if season is not None:
        e["season"] = season
    return e


@pytest.mark.parametrize("episodes,seasons_meta", [
    ({"1": [_ep(11, 1, 1), _ep(12, "2", 1)], "2": [_ep(21, 1, 2)]},
     [{"season_number": 1, "name": "Season 1", "cover": "s1.jpg"},
      {"season_number": 2, "name": "Season 2"},
      {"season_number": 3, "name": "Empty season"}]),
    ([[_ep(11, 1, 1), _ep(12, 2, 1)], [_ep(21, 1, 2)]], []),
    ([_ep(12, 2, "1"), _ep(11, 1, "1"), _ep(21, 1, "2")], None),
    ({"2": [_ep(21, 1)], "1": [_ep(11, 1), _ep(12, 2)]}, None),
])
def test_series_info_shapes(episodes, seasons_meta):
    body = {"info": {"name": "Show", "plot": "Plot", "cover": "c.jpg"}, "episodes": episodes}
    if seasons_meta is not None:
        body["seasons"] = seasons_meta
    cl, fetch = client({"get_series_info": (200, jbody(body))})
    data = cl.series_info("77")
    assert fetch.last_query()["series_id"] == ["77"]
    assert data["info"]["name"] == "Show"
    nums = [s["num"] for s in data["seasons"]]
    assert nums == [1, 2]
    s1 = data["seasons"][0]
    assert [e["num"] for e in s1["episodes"]] == [1, 2]
    assert s1["episodes"][0]["id"] == "11" and s1["episodes"][0]["duration"] == 2700
    assert s1["episodes"][0]["season"] == 1
    assert data["seasons"][1]["num"] == 2


def test_short_epg_and_table_return_listings():
    lst = {"epg_listings": [{"title": "VGl0bGU=", "start_timestamp": "1"}]}
    cl, fetch = client({"get_short_epg": (200, jbody(lst)),
                        "get_simple_data_table": (200, jbody(lst))})
    assert cl.short_epg("101", limit=3) == lst["epg_listings"]
    assert fetch.last_query()["limit"] == ["3"]
    assert cl.epg_table("101") == lst["epg_listings"]
    cl, _ = client({"get_short_epg": (200, jbody({"epg_listings": None}))})
    assert cl.short_epg("101") == []


# ---- URLs and redaction --------------------------------------------------------------------

def test_stream_urls():
    c = Credentials(SERVER, "u@x", "p/w")
    assert xtream.live_url(c, "101", "ts") == SERVER + "/live/u%40x/p%2Fw/101.ts"
    assert xtream.live_url(c, "101", "m3u8").endswith("/101.m3u8")
    assert xtream.movie_url(c, "501", "mkv") == SERVER + "/movie/u%40x/p%2Fw/501.mkv"
    assert xtream.episode_url(c, "11", "mp4") == SERVER + "/series/u%40x/p%2Fw/11.mp4"
    assert xtream.timeshift_url(c, "101", "2026-12-20 21:05:00", 55) == \
        SERVER + "/timeshift/u%40x/p%2Fw/55/2026-12-20:21-05/101.ts"
    assert xtream.xmltv_url(c) == SERVER + "/xmltv.php?username=u%40x&password=p%2Fw"


def test_redact_hides_password_and_user_paths():
    c = creds()
    lines = [
        xtream.live_url(c, "101", "ts"),
        xtream.movie_url(c, "5", "mkv"),
        xtream.timeshift_url(c, "101", "2026-12-20 21:05:00", 55),
        xtream.xmltv_url(c),
        SERVER + "/player_api.php?username=%s&password=%s&action=x" % (USER, PASSWORD),
        "error with %s inside" % PASSWORD,
        "http://%s:%s@fake.example/" % (USER, PASSWORD),
    ]
    for line in lines:
        out = xtream.redact(line, c)
        assert PASSWORD not in out, out
        assert "/%s/" % USER not in out, out
        assert "username=%s" % USER not in out, out
    assert xtream.redact("plain text", None) == "plain text"


def test_list_call_with_wrong_login_is_auth_error():
    cl, _ = client({"get_live_categories": (200, jbody({"user_info": {"auth": 0}}))})
    with pytest.raises(XtreamError) as err:
        cl.live_categories()
    assert err.value.kind == "auth"


def test_damaged_or_mislabelled_gzip():
    bad = bytearray(jbody(LOGIN_OK, gz=True))
    for i in range(12, 30):
        bad[i] ^= 0xFF
    cl, _ = client({None: (200, bytes(bad))})
    with pytest.raises(XtreamError) as err:
        cl.login()
    assert err.value.kind == "bad_response"
    cl, _ = client({None: (200, jbody(LOGIN_OK), {"Content-Encoding": "gzip"})})
    assert cl.login()["status"] == "Active"


def test_malformed_server_address_is_bad_server():
    with pytest.raises(XtreamError) as err:
        normalize_server("http://[::1")
    assert err.value.kind == "bad_server"


def test_login_block_as_category_answer_gives_no_blank_rows():
    cl, _ = client({"get_vod_categories": (200, jbody(LOGIN_OK))})
    assert cl.vod_categories() == []
