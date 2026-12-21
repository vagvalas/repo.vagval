# -*- coding: utf-8 -*-
from urllib.parse import quote
from xml.etree import ElementTree

from valtream_helpers import PASSWORD, SERVER, USER
from valtream import guide
from valtream.xtream import Credentials

CREDS = Credentials(SERVER, USER, PASSWORD)
CATS = [{"id": "2", "name": 'GR | Ταινίες; "Cinema"'}, {"id": "1", "name": "GR | News"}]
STREAMS = [
    {"id": "101", "name": "ΕΡΤ1 HD", "icon": "http://logo/1.png", "epg_id": "ert1.gr",
     "category_id": "1", "archive": True, "archive_days": 3},
    {"id": "201", "name": 'Cine "Max"\nHD', "icon": "", "epg_id": "", "category_id": "2",
     "archive": False, "archive_days": 0},
    {"id": "301", "name": "Hidden", "icon": "", "epg_id": "x", "category_id": "9",
     "archive": False, "archive_days": 0},
    {"id": "102", "name": "ΕΡΤ2", "icon": "", "epg_id": "ert2.gr", "category_id": "1",
     "archive": False, "archive_days": 0},
]


def test_m3u_filters_and_orders_by_category():
    text = guide.build_m3u(CREDS, "ts", CATS, STREAMS)
    lines = text.splitlines()
    assert lines[0] == "#EXTM3U"
    urls = [l for l in lines if l.startswith("http")]
    assert [u.rsplit("/", 1)[1] for u in urls] == ["201.ts", "101.ts", "102.ts"]
    assert "Hidden" not in text
    assert guide.channel_count(text) == 3


def test_m3u_escapes_names():
    text = guide.build_m3u(CREDS, "ts", CATS, STREAMS)
    cine = [l for l in text.splitlines() if "Cine" in l][0]
    assert cine == ("#EXTINF:-1 tvg-name=\"Cine 'Max' HD\" "
                    "group-title=\"GR | Ταινίες, 'Cinema'\",Cine 'Max' HD")
    assert len(text.splitlines()) == 1 + 2 * 3  # no stray line breaks


def test_m3u_catchup_attrs():
    text = guide.build_m3u(CREDS, "m3u8", CATS, STREAMS)
    ert1 = [l for l in text.splitlines() if "ΕΡΤ1" in l][0]
    assert 'tvg-id="ert1.gr"' in ert1 and 'tvg-logo="http://logo/1.png"' in ert1
    assert 'catchup="xc" catchup-days="3"' in ert1
    ert2 = [l for l in text.splitlines() if "ΕΡΤ2" in l][0]
    assert "catchup" not in ert2
    assert SERVER + "/live/%s/%s/101.m3u8" % (USER, quote(PASSWORD, safe="")) in text


def test_instance_xml_values():
    xml = guide.instance_xml("special://profile/addon_data/plugin.video.valtream/guide/valtv.m3u",
                             SERVER + "/xmltv.php?username=u&password=p", user_agent="VLC/3")
    root = ElementTree.fromstring(xml)
    assert root.tag == "settings" and root.get("version") == "2"
    values = dict((s.get("id"), s.text) for s in root.iter("setting"))
    assert values["kodi_addon_instance_name"] == "Val TV"
    assert values["kodi_addon_instance_enabled"] == "true"
    assert values["m3uPathType"] == "0" and values["epgPathType"] == "1"
    assert values["m3uRefreshMode"] == "1" and values["catchupEnabled"] == "true"
    assert values["epgUrl"] == SERVER + "/xmltv.php?username=u&password=p"
    assert values["defaultUserAgent"] == "VLC/3"
    assert "defaultUserAgent" not in guide.instance_xml("a", "b")


def test_instance_xml_escapes():
    xml = guide.instance_xml('/tmp/a&b<"c>.m3u', "http://h/x.php?a=1&b=<2>")
    values = dict((s.get("id"), s.text) for s in ElementTree.fromstring(xml).iter("setting"))
    assert values["m3uPath"] == '/tmp/a&b<"c>.m3u'
    assert values["epgUrl"] == "http://h/x.php?a=1&b=<2>"


def test_instance_name_of():
    assert guide.instance_name_of(guide.instance_xml("a", "b")) == "Val TV"
    assert guide.instance_name_of("<settings/>") is None
    assert guide.instance_name_of("not xml") is None


def _inst(name):
    return ('<settings version="2"><setting id="kodi_addon_instance_name">%s</setting>'
            '<setting id="m3uUrl">http://list/%s.m3u</setting></settings>' % (name, name))


def test_pick_instance_new_when_none():
    assert guide.pick_instance({}) == 1
    assert guide.pick_instance({1: _inst("My IPTV"), 3: _inst("Other")}) == 4


def test_pick_instance_reuses_recorded_or_named():
    existing = {1: _inst("My IPTV"), 2: _inst("Val TV")}
    assert guide.pick_instance(existing, recorded=2) == 2
    assert guide.pick_instance(existing, recorded=None) == 2
    # recorded number now belongs to someone else: do not take it over
    assert guide.pick_instance({1: _inst("My IPTV")}, recorded=1) == 2
    assert guide.owned_instance({1: _inst("My IPTV")}, recorded=1) is None
    assert guide.owned_instance(existing, recorded=2) == 2


def test_instance_numbers():
    names = ["settings.xml", "instance-settings-2.xml", "instance-settings-10.xml",
             "instance-settings-x.xml", "channelGroups"]
    assert guide.instance_numbers(names) == [2, 10]


def test_pick_instance_takes_over_blank_default_instance():
    blank = ('<settings version="2"><setting id="kodi_addon_instance_name">IPTV Simple Client'
             '</setting><setting id="m3uPathType" default="true">1</setting>'
             '<setting id="m3uUrl" default="true"></setting></settings>')
    configured = ('<settings version="2"><setting id="m3uUrl">http://my/list.m3u</setting>'
                  '</settings>')
    assert guide.is_blank(blank) and not guide.is_blank(configured)
    assert not guide.is_blank("broken <xml")
    assert guide.pick_instance({1: blank}) == 1
    assert guide.pick_instance({1: configured, 2: blank}) == 2
    assert guide.pick_instance({1: configured}) == 2


def test_instance_xml_keeps_users_own_tweaks():
    first = guide.instance_xml("m.m3u", "http://h/x.php?a=1&b=2", user_agent="VLC/3")
    tweaked = first.replace(
        "</settings>",
        '    <setting id="epgTimeShift">1.5</setting>\n'
        '    <setting id="startNum" default="true">1</setting>\n</settings>')
    again = guide.instance_xml("m.m3u", "http://h/new.php", existing=tweaked)
    root = ElementTree.fromstring(again)
    values = dict((s.get("id"), s.text) for s in root.iter("setting"))
    assert values["epgTimeShift"] == "1.5" and values["startNum"] == "1"
    assert values["epgUrl"] == "http://h/new.php"
    assert "defaultUserAgent" not in values  # the UA was cleared in our settings
    ids = [s.get("id") for s in root.iter("setting")]
    assert len(ids) == len(set(ids))
    assert [s for s in root.iter("setting") if s.get("id") == "startNum"][0].get("default") == "true"
    assert guide.instance_xml("a", "b", existing="not xml") == guide.instance_xml("a", "b")


def test_named_instance_finds_ours_without_state():
    existing = {1: _inst("My IPTV"), 3: guide.instance_xml("a", "b")}
    assert guide.named_instance(existing, None) == 3
    assert guide.named_instance({1: _inst("My IPTV")}, None) is None


def test_m3u_adds_user_lists_as_groups_and_keeps_hidden_list_channels():
    all_cats = CATS + [{"id": "9", "name": "XXX"}]
    groups = {"101": ["Αγαπημένα", "Sport; HD"], "301": ["Αγαπημένα"]}
    extra = [{"id": "301", "name": "Old snapshot", "category_id": "9", "epg_id": ""},
             {"id": "999", "name": "Gone from provider", "category_id": "9", "epg_id": ""}]
    text = guide.build_m3u(CREDS, "ts", CATS, STREAMS, groups=groups, extra=extra,
                           all_cats=all_cats)
    ert1 = [l for l in text.splitlines() if "ΕΡΤ1" in l][0]
    assert 'group-title="GR | News;Αγαπημένα;Sport, HD"' in ert1
    hidden = [l for l in text.splitlines() if "Hidden" in l][0]  # fresh data wins over snapshot
    assert 'group-title="XXX;Αγαπημένα"' in hidden
    assert "Gone from provider" not in text  # no dead entries in the guide
    assert guide.channel_count(text) == 4
