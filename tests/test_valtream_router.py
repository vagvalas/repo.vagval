# -*- coding: utf-8 -*-
"""Runs the plugin's screens and actions against Kodi stubs and the fake Xtream server."""
import os
import sys
from urllib.parse import parse_qsl, urlsplit

import pytest

from urllib.parse import quote

from valtream_helpers import PASSWORD, REPO, USER

QPW = quote(PASSWORD, safe="")

sys.path.insert(0, os.path.join(REPO, "tests", "kodistubs"))

import valtream_fake_server  # noqa: E402
from kodistate import state  # noqa: E402
from valtream import guidectl, kodi, router  # noqa: E402

BASE_URL = "plugin://plugin.video.valtream/"


@pytest.fixture(scope="module")
def server():
    srv, fake, base = valtream_fake_server.start(user=USER, password=PASSWORD)
    yield fake, base
    srv.shutdown()


@pytest.fixture
def kodi_env(tmp_path, server):
    fake, base = server
    state.reset(str(tmp_path))
    state.settings.update({"server": base, "username": USER, "password": PASSWORD})
    fake.requests[:] = []
    yield fake, base
    # nothing may ever be logged with the password in it
    from urllib.parse import quote, quote_plus
    for _level, line in state.logs:
        for form in (PASSWORD, quote(PASSWORD, safe=""), quote_plus(PASSWORD)):
            assert form not in line, line
    assert not state.missing_strings, state.missing_strings


def run(query="", handle=1):
    state.items, state.ended, state.resolved = [], [], []
    router.run([BASE_URL, str(handle), "?" + query if query else ""])
    return state.items


def params(url):
    return dict(parse_qsl(urlsplit(url).query))


def labels(items):
    return [li.label for _url, li, _folder in items]


def test_main_menu_without_login(tmp_path):
    state.reset(str(tmp_path))
    items = run()
    assert len(items) == 2 and all(params(u)["m"] == "settings" for u, _l, _f in items)
    run("m=settings", handle=-1)
    assert state.opened_settings == 1


def test_main_menu(kodi_env):
    items = run()
    assert labels(items)[:6] == ["[B]My channels[/B]", "[B]My movies[/B]", "[B]My series[/B]",
                                 "Live TV", "Movies", "Series"]
    assert state.ended == [True]
    assert kodi_env[0].requests == []  # the main menu makes no network call


def test_live_categories_hide_adult_and_filter(kodi_env):
    assert labels(run("k=live&m=cats")) == ["GR | Ειδήσεις", "GR | Ταινίες", "UK | Sport"]
    state.settings["category_filter"] = "gr"
    assert labels(run("k=live&m=cats")) == ["GR | Ειδήσεις", "GR | Ταινίες"]
    state.settings["hide_adult"] = "false"
    state.settings["category_filter"] = ""
    assert "XXX Adult" in labels(run("k=live&m=cats"))


def test_live_channels_now_playing_and_play(kodi_env):
    fake, base = kodi_env
    items = run("c=1&m=live")
    assert len(items) == 3
    url, li, folder = items[0]
    assert li.label.startswith("ΕΡΤ1 HD") and "|" in li.label  # what's on now
    assert li.props["IsPlayable"] == "true" and not folder
    assert any("Catch-up" in label for label, _cmd in li.context)
    assert items[2][1].label == "Βουλή TV"  # no EPG id: plain name
    run(url.split("?", 1)[1])
    ok, resolved = state.resolved[0]
    assert ok and resolved.path == "%s/live/%s/%s/101.ts" % (base, USER, QPW)
    assert resolved.content_lookup is False and resolved.mime == "video/mp2t"
    assert not [r for r in fake.requests if r.startswith("/live/")]  # no probing request


def test_hls_and_custom_user_agent(kodi_env):
    state.settings.update({"stream_format": "1", "user_agent": "VLC/3.0"})
    run("id=101&k=live&m=play")
    path = state.resolved[0][1].path
    assert path.endswith("/101.m3u8|User-Agent=VLC/3.0")


def test_movies_recent_details_and_play(kodi_env):
    fake, base = kodi_env
    items = run("c=recent&m=vod")
    assert labels(items) == ["Η Δοκιμαστική Ταινία", "Demo Movie Two", "Παλιά Ταινία"]
    assert items[0][1].tag.values["year"] == 2024
    assert state.content == "movies"
    run("id=501&m=vodinfo", handle=-1)
    assert "Υπόθεση" in state.dialogs[-1][1]
    run(items[0][0].split("?", 1)[1])
    assert state.resolved[0][1].path == "%s/movie/%s/%s/501.mp4" % (base, USER, QPW)


def test_series_seasons_episodes_play(kodi_env):
    fake, base = kodi_env
    shows = run("c=20&m=series")
    assert labels(shows) == ["Η Δοκιμαστική Σειρά", "Demo Show"]
    seasons = run(shows[0][0].split("?", 1)[1])
    assert labels(seasons) == ["Σεζόν 1", "Season 2"]
    eps = run(seasons[1][0].split("?", 1)[1])
    assert labels(eps) == ["01. Επεισόδιο 1", "02. Επεισόδιο 2", "03. Επεισόδιο 3"]
    run(eps[0][0].split("?", 1)[1])
    assert state.resolved[0][1].path == "%s/series/%s/%s/77201.mp4" % (base, USER, QPW)


def test_catchup_flow(kodi_env):
    fake, base = kodi_env
    channels = run("m=cu")
    assert labels(channels) == ["ΕΡΤ1 HD", "Cine Demo 1"]
    days = run(channels[0][0].split("?", 1)[1])
    assert len(days) >= 3 and days[0][1].label.split()[0] in ("Today", "Yesterday")
    progs = run(days[0][0].split("?", 1)[1])
    assert progs, "no past programmes on the newest day"
    q = params(progs[0][0])
    assert q["k"] == "ts" and q["d"] == "60"
    run(progs[0][0].split("?", 1)[1])
    path = state.resolved[0][1].path
    date, clock = q["st"].split(" ")
    expected = "%s/timeshift/%s/%s/60/%s:%s/101.ts" % (
        base, USER, QPW, date, clock[:5].replace(":", "-"))
    assert path == expected
    assert progs[0][1].label.startswith(clock[:5])  # label time = the server's start time here


def test_search_asks_then_lists(kodi_env):
    state.keyboard_text = "ερτ"
    run("k=live&m=search")
    assert state.ended == [False]
    cmd = state.builtins[-1]
    assert cmd.startswith("Container.Update(") and "q=%CE%B5%CF%81%CF%84" in cmd
    items = run("k=live&m=search&q=ερτ")
    assert labels(items)[0].startswith("ΕΡΤ1 HD") and len(items) == 2
    assert labels(run("k=vod&m=search&q=ταινια")) == ["Η Δοκιμαστική Ταινία", "Παλιά Ταινία"]


def test_account_and_programme(kodi_env):
    run("m=account", handle=-1)
    assert "Active" in state.dialogs[-1][1]
    run("id=101&m=epg", handle=-1)
    assert state.dialogs[-1][0] == "textviewer"
    run("m=test", handle=-1)
    assert state.dialogs[-1][1].startswith("Connected.")


def test_wrong_password_shows_message_not_traceback(kodi_env):
    state.settings["password"] = "wrong-one"
    run("k=live&m=cats")
    assert state.ended == [False]
    assert state.dialogs[-1] == ("ok", kodi.tr(32100))
    run("m=test", handle=-1)
    assert state.dialogs[-1] == ("ok", kodi.tr(32100))


def test_bad_server_and_unreachable(kodi_env):
    state.settings["server"] = "rtmp://nope"
    run("k=live&m=cats")
    assert state.dialogs[-1] == ("ok", kodi.tr(32104))
    state.settings["server"] = "http://127.0.0.1:9"  # nothing listens there
    run("k=live&m=cats")
    assert state.dialogs[-1] == ("ok", kodi.tr(32102))


def test_failed_play_resolves_false(kodi_env):
    state.settings["server"] = "rtmp://nope"
    run("id=101&k=live&m=play")
    assert state.resolved and state.resolved[0][0] is False


def test_cache_avoids_second_request(kodi_env):
    fake, _ = kodi_env
    run("k=vod&m=cats")
    n = len(fake.requests)
    run("k=vod&m=cats")
    assert len(fake.requests) == n
    run("m=clear_cache", handle=-1)
    run("k=vod&m=cats")
    assert len(fake.requests) == n + 1


# ---- TV guide ---------------------------------------------------------------------------------

def pvr_dir():
    return state.translate("special://profile/addon_data/pvr.iptvsimple/")


def instance_files():
    try:
        return sorted(f for f in os.listdir(pvr_dir()) if f.startswith("instance-settings"))
    except OSError:
        return []


def test_guide_on_installs_pvr_and_writes_instance(kodi_env):
    fake, base = kodi_env
    state.yesno_answer = True  # install yes; then "open now?" yes too
    run("m=guide_on", handle=-1)
    assert "InstallAddon(pvr.iptvsimple)" in state.builtins
    assert instance_files() == ["instance-settings-1.xml"]
    with open(os.path.join(pvr_dir(), "instance-settings-1.xml"), encoding="utf-8") as f:
        xml = f.read()
    assert "<setting id=\"kodi_addon_instance_name\">Val TV</setting>" in xml
    assert "special://profile/addon_data/plugin.video.valtream/guide/valtv.m3u" in xml
    assert "%s/xmltv.php?username=%s&amp;password=%s" % (base, USER, QPW) in xml
    m3u = state.translate("special://profile/addon_data/plugin.video.valtream/guide/valtv.m3u")
    with open(m3u, encoding="utf-8") as f:
        text = f.read()
    assert text.count("#EXTINF") == 5 and "Adult" not in text
    assert 'catchup="xc" catchup-days="3"' in text
    toggles = [p["enabled"] for m, p in state.jsonrpc_calls if m == "Addons.SetAddonEnabled"]
    assert toggles == [False, True]
    assert state.pvr["enabled"] is True
    assert "ActivateWindow(TVGuide)" in state.builtins
    assert guidectl.is_on(kodi.Context())
    items = run("m=guide")
    assert labels(items)[0] == "TV guide: on"


def test_guide_install_declined_or_failed(kodi_env):
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    assert instance_files() == [] and "InstallAddon(pvr.iptvsimple)" not in state.builtins
    state.yesno_answer, state.install_works = True, False
    run("m=guide_on", handle=-1)
    assert instance_files() == []
    assert state.dialogs[-1] == ("ok", kodi.tr(32122))


def test_guide_needs_kodi_20(kodi_env):
    state.infolabels["System.BuildVersion"] = "19.5 (19.5.0)"
    run("m=guide_on", handle=-1)
    assert state.dialogs[-1] == ("ok", kodi.tr(32120))


def test_guide_keeps_other_instances_and_off_restores(kodi_env):
    os.makedirs(pvr_dir())
    mine = ('<settings version="2"><setting id="kodi_addon_instance_name">My list</setting>'
            '<setting id="m3uUrl">http://my/list.m3u</setting></settings>')
    with open(os.path.join(pvr_dir(), "instance-settings-1.xml"), "w") as f:
        f.write(mine)
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    assert instance_files() == ["instance-settings-1.xml", "instance-settings-2.xml"]
    run("m=guide_on", handle=-1)  # again = update, same instance
    assert instance_files() == ["instance-settings-1.xml", "instance-settings-2.xml"]
    run("m=guide_off", handle=-1)
    assert instance_files() == ["instance-settings-1.xml"]
    with open(os.path.join(pvr_dir(), "instance-settings-1.xml")) as f:
        assert f.read() == mine
    assert state.pvr["enabled"] is True  # the user's own list keeps working
    assert not guidectl.is_on(kodi.Context())


def test_guide_off_alone_leaves_pvr_disabled(kodi_env):
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    run("m=guide_off", handle=-1)
    assert instance_files() == [] and state.pvr["enabled"] is False


def test_service_refresh_applies_filter_and_login_changes(kodi_env):
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    state.jsonrpc_calls[:] = []
    assert guidectl.refresh(kodi.Context()) is False  # nothing due, nothing changed
    state.settings["category_filter"] = "GR"
    assert guidectl.refresh(kodi.Context(), settings_changed=True) is True
    m3u = state.translate("special://profile/addon_data/plugin.video.valtream/guide/valtv.m3u")
    with open(m3u, encoding="utf-8") as f:
        assert f.read().count("#EXTINF") == 4
    toggles = [p["enabled"] for m, p in state.jsonrpc_calls if m == "Addons.SetAddonEnabled"]
    assert toggles == [False, True]
    # unrelated settings change: no restart
    state.jsonrpc_calls[:] = []
    guidectl.refresh(kodi.Context(), settings_changed=True)
    assert not [c for c in state.jsonrpc_calls if c[0] == "Addons.SetAddonEnabled"]
    # a day later the list is refreshed without restarting iptvsimple
    import time
    assert guidectl.refresh(kodi.Context(), now=time.time() + 13 * 3600) is True
    assert not [c for c in state.jsonrpc_calls if c[0] == "Addons.SetAddonEnabled"]


def test_refresh_does_nothing_when_guide_off(kodi_env):
    fake, _ = kodi_env
    assert guidectl.refresh(kodi.Context(), settings_changed=True) is False
    assert fake.requests == []


# ---- review follow-ups ------------------------------------------------------------------------

def test_malformed_server_address_shows_message(kodi_env):
    state.settings["server"] = "http://[::1"
    run("k=live&m=cats")
    assert state.ended == [False]
    assert state.dialogs[-1] == ("ok", kodi.tr(32104))


def test_empty_lists_are_not_cached(kodi_env):
    fake, base = kodi_env
    ctx = kodi.Context()
    calls = []
    assert ctx.cached("x", 3600, lambda: calls.append(1) or []) == []
    assert ctx.cached("x", 3600, lambda: calls.append(1) or []) == []
    assert len(calls) == 2


def test_now_playing_survives_a_broken_worker(kodi_env):
    from valtream import xtream

    def fetch(url, headers, timeout):
        if "get_short_epg" in url and "stream_id=101" in url:
            raise RuntimeError("boom")
        return xtream.urllib_fetch(url, headers, timeout)

    state.items, state.ended = [], []
    router.run([BASE_URL, "1", "?c=1&m=live"], fetch=fetch)
    assert state.ended == [True]
    names = [li.label for _u, li, _f in state.items]
    assert names[0] == "ΕΡΤ1 HD"  # no now-playing for the broken one
    assert "|" in names[1]          # the others still have it


def test_guide_off_without_state_file_still_removes_our_instance(kodi_env):
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    os.remove(state.translate(
        "special://profile/addon_data/plugin.video.valtream/guide/state.json"))
    run("m=guide_off", handle=-1)
    assert instance_files() == []


def test_guide_off_does_not_enable_a_disabled_pvr(kodi_env):
    os.makedirs(pvr_dir())
    with open(os.path.join(pvr_dir(), "instance-settings-1.xml"), "w") as f:
        f.write('<settings version="2"><setting id="m3uUrl">http://my/list.m3u</setting>'
                '</settings>')
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    state.pvr["enabled"] = False  # the user disabled IPTV Simple meanwhile
    run("m=guide_off", handle=-1)
    assert state.pvr["enabled"] is False


def test_reapply_keeps_tweaks_made_in_iptvsimple(kodi_env):
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    path = os.path.join(pvr_dir(), "instance-settings-1.xml")
    with open(path, encoding="utf-8") as f:
        xml = f.read()
    with open(path, "w", encoding="utf-8") as f:
        f.write(xml.replace("</settings>",
                            '    <setting id="catchupCorrection">1</setting>\n</settings>'))
    state.settings["user_agent"] = "VLC/3.0"
    run("m=guide_on", handle=-1)
    with open(path, encoding="utf-8") as f:
        xml = f.read()
    assert '<setting id="catchupCorrection">1</setting>' in xml
    assert '<setting id="defaultUserAgent">VLC/3.0</setting>' in xml


def test_service_applies_a_login_change_even_after_a_failed_try(kodi_env):
    fake, base = kodi_env
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    sys.path.insert(0, os.path.join(REPO, "matrix", "plugin.video.valtream"))
    import service
    state.settings["user_agent"] = "VLC/3.0"
    good_server = state.settings["server"]
    state.settings["server"] = "http://127.0.0.1:9"  # provider unreachable for a moment
    assert service.tick(pending=True, force=False) is None  # caller keeps it pending
    state.settings["server"] = good_server
    # even without the pending flag, the changed login is noticed and applied
    assert service.tick(pending=False, force=False) is True
    with open(os.path.join(pvr_dir(), "instance-settings-1.xml"), encoding="utf-8") as f:
        assert '<setting id="defaultUserAgent">VLC/3.0</setting>' in f.read()


def test_refresh_waits_when_guide_files_are_busy(kodi_env):
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    lock = state.translate("special://profile/addon_data/plugin.video.valtream/guide/lock")
    open(lock, "w").close()
    assert guidectl.refresh(kodi.Context(), force=True) is None
    os.remove(lock)
    assert guidectl.refresh(kodi.Context(), force=True) is True


def test_main_menu_shows_guide_state(kodi_env):
    assert "TV guide" in labels(run())
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    assert "TV guide: on" in labels(run())


# ---- 1.1.0: my lists and saved views ----------------------------------------------------------

def ctx_route(li, label_start):
    for label, cmd in li.context:
        if label.startswith(label_start):
            return cmd[cmd.index("?") + 1:-1]
    raise AssertionError("no context entry %r in %r" % (label_start, li.context))


def test_my_lists_start_with_favourites(kodi_env):
    items = run("k=live&m=my")
    assert labels(items)[0].startswith("Favourites") and "(0)" in labels(items)[0]
    assert labels(items)[-1] == "[B]+ New list[/B]"
    run("m=mylist&k=live&l=1")
    assert state.dialogs[-1][0] == "notification"  # empty-list hint


def test_add_channel_to_list_then_manage_it(kodi_env):
    ch = run("c=1&m=live")
    state.select_answer = 0  # Favourites
    run(ctx_route(ch[0][1], "Add to list"), handle=-1)
    assert state.dialogs[-2] == ("select", ["Favourites", "+ New list"])
    assert state.dialogs[-1] == ("notification", 'Added to "Favourites"')
    run(ctx_route(ch[0][1], "Add to list"), handle=-1)
    assert state.dialogs[-1] == ("notification", 'Already in "Favourites"')
    state.select_answer, state.keyboard_text = 1, "Ειδήσεις"  # "+ New list" on the spot
    run(ctx_route(ch[1][1], "Add to list"), handle=-1)
    assert state.dialogs[-1] == ("notification", 'Added to "Ειδήσεις"')
    run(ctx_route(ch[2][1], "Add to list"), handle=-1)  # index 1 is now "Ειδήσεις"
    assert labels(run("k=live&m=my")) == [
        "Favourites  [COLOR FF9E9E9E](1)[/COLOR]", "Ειδήσεις  [COLOR FF9E9E9E](2)[/COLOR]",
        "[B]+ New list[/B]"]
    # rename shows the current name in the keyboard
    state.keyboard_text = "News"
    run(ctx_route(run("k=live&m=my")[1][1], "Rename list"), handle=-1)
    assert state.keyboard_defaults[-1] == "Ειδήσεις"
    assert labels(run("k=live&m=my"))[1].startswith("News")
    # delete asks first
    state.yesno_answer = False
    run(ctx_route(run("k=live&m=my")[1][1], "Delete list"), handle=-1)
    assert len(run("k=live&m=my")) == 3
    state.yesno_answer = True
    run(ctx_route(run("k=live&m=my")[1][1], "Delete list"), handle=-1)
    assert labels(run("k=live&m=my")) == ["Favourites  [COLOR FF9E9E9E](1)[/COLOR]",
                                          "[B]+ New list[/B]"]
    # "+ New list" from the My channels screen
    state.keyboard_text = "Sport"
    run("k=live&m=list_new", handle=-1)
    assert labels(run("k=live&m=my"))[1].startswith("Sport")


def test_list_items_play_move_and_remove(kodi_env):
    fake, base = kodi_env
    ch = run("c=1&m=live")
    state.select_answer = 0
    for row in ch:
        run(ctx_route(row[1], "Add to list"), handle=-1)
    items = run("m=mylist&k=live&l=1")
    assert [li.label.split(" [")[0] for _u, li, _f in items] == ["ΕΡΤ1 HD", "ΕΡΤ News", "Βουλή TV"]
    run(ctx_route(items[2][1], "Move up"), handle=-1)
    assert "Container.Refresh" in state.builtins
    items = run("m=mylist&k=live&l=1")
    assert [li.label.split(" [")[0] for _u, li, _f in items][1] == "Βουλή TV"
    run(ctx_route(items[0][1], "Remove from list"), handle=-1)
    items = run("m=mylist&k=live&l=1")
    assert len(items) == 2
    run(items[0][0].split("?", 1)[1])
    assert state.resolved[0][1].path.endswith("/103.ts")


def test_movies_and_series_lists(kodi_env):
    state.select_answer = 0
    movies = run("c=recent&m=vod")
    run(ctx_route(movies[1][1], "Add to list"), handle=-1)
    mine = run("m=mylist&k=vod&l=1")
    assert labels(mine) == ["Demo Movie Two"] and state.content == "movies"
    shows = run("c=20&m=series")
    run(ctx_route(shows[0][1], "Add to list"), handle=-1)
    mine = run("m=mylist&k=series&l=1")
    assert labels(mine) == ["Η Δοκιμαστική Σειρά"]
    assert labels(run(mine[0][0].split("?", 1)[1])) == ["Σεζόν 1", "Season 2"]


def test_search_results_can_be_added_to_lists(kodi_env):
    state.select_answer = 0
    found = run("k=vod&m=search&q=ταινια")
    run(ctx_route(found[0][1], "Add to list"), handle=-1)
    assert labels(run("m=mylist&k=vod&l=1")) == ["Η Δοκιμαστική Ταινία"]


def test_lists_are_per_account(kodi_env):
    state.select_answer = 0
    run(ctx_route(run("c=1&m=live")[0][1], "Add to list"), handle=-1)
    state.settings["username"] = "someone-else"
    assert "(0)" in labels(run("k=live&m=my"))[0]


def test_channel_lists_become_guide_groups(kodi_env):
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    state.settings["category_filter"] = "GR"  # UK | Sport is hidden...
    run("m=guide_on", handle=-1)
    m3u = state.translate("special://profile/addon_data/plugin.video.valtream/guide/valtv.m3u")
    with open(m3u, encoding="utf-8") as f:
        assert "Sport Demo UK" not in f.read()
    state.settings["category_filter"] = ""
    sport = run("c=3&m=live")
    state.settings["category_filter"] = "GR"
    state.select_answer = 0
    state.jsonrpc_calls[:] = []
    run(ctx_route(sport[0][1], "Add to list"), handle=-1)  # ...but a list keeps it
    with open(m3u, encoding="utf-8") as f:
        text = f.read()
    line = [l for l in text.splitlines() if "Sport Demo UK" in l][0]
    assert 'group-title="Favourites"' in line  # the hidden category's name stays hidden
    assert not [c for c in state.jsonrpc_calls if c[0] == "Addons.SetAddonEnabled"]  # no restart


def show_listing(query, focus=500, viewmode="Thumbnail"):
    """What Kodi reports while it shows one of our listings in the Videos window."""
    state.conditions["Window.IsMedia"] = True
    state.window_id = 10025
    state.infolabels["Container.FolderPath"] = BASE_URL + ("?" + query if query else "")
    state.infolabels["Container.Viewmode"] = viewmode
    state.focus_id = focus


def set_views():
    return [b for b in state.builtins if b.startswith("Container.SetViewMode")]


def views_file():
    return state.translate("special://profile/addon_data/plugin.video.valtream/views.json")


def keep(kind, focus=500, viewmode="Thumbnail"):
    show_listing("m=viewpick&v=" + kind, focus, viewmode)
    run("m=viewsave&v=" + kind, handle=-1)


def test_views_screen_lists_every_kind_with_its_view(kodi_env):
    items = run("m=views")
    assert len(items) == 8
    assert labels(items)[0] == "Categories (countries, years...): [COLOR FF9E9E9E]skin default[/COLOR]"
    keep("movies")
    assert "Movies: [COLOR FF9E9E9E]Thumbnail[/COLOR]" in labels(run("m=views"))


def test_view_sample_has_the_kind_of_screen_and_a_keep_item(kodi_env):
    items = run("m=viewpick&v=movies")
    assert state.content == "movies"  # same content type as real movie screens: same views
    assert params(items[0][0]) == {"m": "viewsave", "v": "movies"} and not items[0][2]
    assert len(items) == 9 and all(params(u)["m"] == "noop" for u, _l, _f in items[1:])
    assert items[1][1].art["poster"].endswith("icon.png")
    run("m=viewpick&v=categories")
    assert state.content == "files"


def test_keeping_a_view_and_using_it_per_kind(kodi_env):
    keep("categories", focus=50, viewmode="List")
    assert state.dialogs[-1] == ("notification", 'Kept "List" for categories')
    assert "Action(Back)" in state.builtins
    keep("movies", focus=500, viewmode="Thumbnail")
    state.builtins[:] = []
    show_listing("k=vod&m=cats")
    run("k=vod&m=cats")
    assert set_views() == ["Container.SetViewMode(50)"]   # List for the years / countries
    state.builtins[:] = []
    show_listing("c=10&m=vod")
    run("c=10&m=vod")
    assert set_views() == ["Container.SetViewMode(500)"]  # Thumbnail for the movies inside
    state.builtins[:] = []
    show_listing("c=1&m=live")
    run("c=1&m=live")
    assert set_views() == []  # channels: still the skin's default


def test_keeping_refuses_a_non_view_control(kodi_env):
    keep("movies", focus=3)  # focus left on the side menu
    assert state.dialogs[-1][0] == "notification" and "Could not read" in state.dialogs[-1][1]
    keep("movies", focus=-1)  # real Kodi raises when nothing has focus
    assert "Could not read" in state.dialogs[-1][1]
    state.infolabels["Container.FolderPath"] = "plugin://plugin.video.other/"
    run("m=viewsave&v=movies", handle=-1)
    assert "Could not read" in state.dialogs[-1][1]
    assert not os.path.exists(views_file())


def test_kept_view_never_lands_on_another_folder(kodi_env):
    keep("categories", focus=50)
    state.builtins[:] = []
    show_listing("")  # the user went back to the main menu before the list appeared
    run("k=live&m=cats")
    assert set_views() == []
    assert any("not applied" in line for _lvl, line in state.logs)


def test_widgets_get_no_views(kodi_env):
    keep("categories", focus=50)
    state.builtins[:] = []
    state.conditions["Window.IsMedia"] = False  # Home screen widget
    state.window_id = 10000
    state.infolabels["Container.FolderPath"] = BASE_URL + "?k=live&m=cats"
    run("k=live&m=cats")
    assert set_views() == []


def test_views_follow_the_skin_and_can_be_reset(kodi_env):
    keep("categories", focus=50)
    state.skin = "skin.arctic.zephyr"
    state.builtins[:] = []
    show_listing("k=live&m=cats")
    run("k=live&m=cats")
    assert set_views() == []  # another skin has its own views
    state.skin = "skin.estuary"
    run("m=views_reset", handle=-1)
    assert not os.path.exists(views_file()) and "Container.Refresh" in state.builtins
    run("k=live&m=cats")
    assert set_views() == []


def test_damaged_views_file_never_breaks_a_screen(kodi_env):
    os.makedirs(os.path.dirname(views_file()), exist_ok=True)
    for junk in ('{"skin.estuary": "x"}', '{"skin.estuary": {"categories": "abc"}}', "[1]",
                 "{broken", '{"skin.estuary": {"categories": {"id": null}}}'):
        with open(views_file(), "w") as f:
            f.write(junk)
        show_listing("k=vod&m=cats")
        run("k=vod&m=cats")
        assert state.ended == [True], junk
    keep("categories", focus=51)  # keeping over junk works too
    with open(views_file()) as f:
        assert '"id": 51' in f.read()


def test_lists_from_a_newer_version_are_not_changed(kodi_env):
    import json
    ctx = kodi.Context()
    path = ctx.lists().path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump({"version": 9, "live": [{"id": "1", "name": "Mine", "items": []}]}, f)
    state.select_answer = 0
    run(ctx_route(run("c=1&m=live")[0][1], "Add to list"), handle=-1)
    assert state.dialogs[-1] == ("ok", kodi.tr(32218))
    with open(path) as f:
        assert json.load(f)["version"] == 9


def test_busy_guide_files_leave_the_list_change_for_the_service(kodi_env):
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    guide_dir = state.translate("special://profile/addon_data/plugin.video.valtream/guide/")
    open(os.path.join(guide_dir, "lock"), "w").close()  # the service is busy
    state.select_answer = 0
    run(ctx_route(run("c=1&m=live")[1][1], "Add to list"), handle=-1)
    assert os.path.exists(os.path.join(guide_dir, "lists-changed"))
    os.remove(os.path.join(guide_dir, "lock"))
    assert guidectl.refresh(kodi.Context()) is True  # picked up on the next round
    assert not os.path.exists(os.path.join(guide_dir, "lists-changed"))
    with open(os.path.join(guide_dir, "valtv.m3u"), encoding="utf-8") as f:
        assert "ΕΡΤ News" in [l for l in f.read().splitlines() if "Favourites" in l][0]


def test_turning_the_guide_off_leaves_no_channel_file(kodi_env):
    state.pvr = {"enabled": True, "version": "21.11.0"}
    state.yesno_answer = False
    run("m=guide_on", handle=-1)
    run("m=guide_off", handle=-1)
    state.select_answer = 0
    run(ctx_route(run("c=1&m=live")[0][1], "Add to list"), handle=-1)
    guide_dir = state.translate("special://profile/addon_data/plugin.video.valtream/guide/")
    assert not os.path.exists(os.path.join(guide_dir, "valtv.m3u"))


