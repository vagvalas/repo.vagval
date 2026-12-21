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
    assert labels(items)[:3] == ["Live TV", "Movies", "Series"]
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
