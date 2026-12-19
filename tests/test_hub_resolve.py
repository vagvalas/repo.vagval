import hub_fakes  # noqa: F401  (sets up sys.path)
from hub_fakes import addon_xml, index_xml

from hublib.config import Config, HubDir, Source, SourceDir, Tier
from hublib.feeds import parse_index
from hublib.resolve import resolve_tier

TIER = Tier("omega", "20.0.0", None, "http://official/")


def feed(*addons):
    return parse_index(index_xml(*addons))


def source(name, pick, exclude=(), dirs=("omega",)):
    return Source(name, "feed", tuple(SourceDir(d, "http://x/" + d, "d/", None, None)
                                      for d in dirs), tuple(pick), tuple(exclude), None, None)


def hdir(src, sdir="omega"):
    return HubDir("%s-%s-omega" % (src, sdir), src, sdir, "omega", "20.0.0", None, "d/")


def cfg(*sources, owners=None, overrides=()):
    return Config("http://b/", (TIER,), dict(owners or {}), frozenset(overrides), tuple(sources))


def ids(result, name):
    return [e.addon_id for e in result.placed.get(name, [])]


def test_resolve_places_pick_and_same_source_dep():
    s = source("umbrella", ["plugin.video.umbrella"])
    d = hdir("umbrella")
    feeds = {d.name: feed(
        addon_xml("plugin.video.umbrella", "1.0", [("script.module.u", "1.0", False),
                                                   ("xbmc.python", "3.0.0", False)]),
        addon_xml("script.module.u", "2.0"))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {}, set())
    assert ids(r, "umbrella-omega-omega") == ["plugin.video.umbrella", "script.module.u"]
    assert r.problems == []


def test_resolve_official_dep_left_to_kodi():
    s = source("umbrella", ["plugin.a"])
    d = hdir("umbrella")
    feeds = {d.name: feed(addon_xml("plugin.a", "1", [("script.module.requests", "2.19.1", False)]))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {"script.module.requests": "2.31.0"}, set())
    assert ids(r, d.name) == ["plugin.a"]
    assert r.problems == []


def test_resolve_official_too_old_drops_pick():
    s = source("alive", ["plugin.video.alivegr"])
    d = hdir("alive")
    feeds = {d.name: feed(addon_xml("plugin.video.alivegr", "1",
                                    [("script.module.resolveurl", "5.1.210", False)]),
                          addon_xml("script.module.resolveurl", "5.1.210"))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {"script.module.resolveurl": "5.1.157"}, set())
    assert r.placed == {}
    assert len(r.problems) == 1
    assert "dropped plugin.video.alivegr" in r.problems[0]
    assert "official has 5.1.157" in r.problems[0]


def test_resolve_owner_source_supplies_dep():
    t0 = source("twilight0", ["plugin.t"], dirs=("main", "libs"))
    sz = source("smrzips", [])
    dt, dz = hdir("twilight0", "main"), hdir("smrzips")
    feeds = {dt.name: feed(addon_xml("plugin.t", "1", [("script.module.resolveurl", None, False)])),
             hdir("twilight0", "libs").name: feed(),
             dz.name: feed(addon_xml("script.module.resolveurl", "5.1.0"))}
    dirs = [dt, hdir("twilight0", "libs"), dz]
    r = resolve_tier(TIER, cfg(t0, sz, owners={"script.module.resolveurl": "smrzips"}),
                     dirs, feeds, {}, set())
    assert ids(r, dt.name) == ["plugin.t"]
    assert ids(r, dz.name) == ["script.module.resolveurl"]
    assert r.problems == []


def test_resolve_exclude_blocks_dep():
    s = source("umbrella", ["plugin.u"], exclude=["plugin.video.youtube"])
    d = hdir("umbrella")
    feeds = {d.name: feed(addon_xml("plugin.u", "1", [("plugin.video.youtube", None, False)]),
                          addon_xml("plugin.video.youtube", "7.0"))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {}, set())
    assert r.placed == {}
    assert len(r.problems) == 1
    assert "dropped plugin.u" in r.problems[0]
    assert "unresolvable dependency plugin.video.youtube" in r.problems[0]


def test_resolve_guard_refuses_own_id_unless_override():
    s = source("fen", ["plugin.video.fenlight"])
    d = hdir("fen")
    feeds = {d.name: feed(addon_xml("plugin.video.fenlight", "2"))}
    own = {"plugin.video.fenlight"}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {}, own)
    assert r.placed == {}
    assert r.problems == ["omega: plugin.video.fenlight refused: served by repository.vagval"]
    r2 = resolve_tier(TIER, cfg(s, overrides=own), [d], feeds, {}, own)
    assert ids(r2, d.name) == ["plugin.video.fenlight"]
    assert r2.problems == []


def test_resolve_pick_in_official_still_placed():
    s = source("a4k", ["service.subtitles.a4ksubtitles"])
    d = hdir("a4k")
    feeds = {d.name: feed(addon_xml("service.subtitles.a4ksubtitles", "3"))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {"service.subtitles.a4ksubtitles": "9"}, set())
    assert ids(r, d.name) == ["service.subtitles.a4ksubtitles"]
    assert r.problems == []


def test_resolve_cycle_and_shared_dep():
    s = source("s", ["p1", "p2"])
    d = hdir("s")
    feeds = {d.name: feed(addon_xml("p1", "1", [("lib.c", None, False)]),
                          addon_xml("p2", "1", [("lib.c", None, False)]),
                          addon_xml("lib.c", "1", [("lib.d", None, False)]),
                          addon_xml("lib.d", "1", [("lib.c", None, False)]))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {}, set())
    assert ids(r, d.name) == ["lib.c", "lib.d", "p1", "p2"]
    assert r.problems == []


def test_resolve_failed_dep_places_nothing_of_that_pick():
    s = source("s", ["p1"])
    d = hdir("s")
    feeds = {d.name: feed(addon_xml("p1", "1", [("ok.dep", None, False), ("bad.dep", None, False)]),
                          addon_xml("ok.dep", "1"))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {}, set())
    assert r.placed == {}
    assert r.problems == ["omega: dropped p1 (unresolvable dependency bad.dep)"]


def test_resolve_reused_dep_still_version_checked():
    s = source("s", ["p1", "p2"])
    d = hdir("s")
    feeds = {d.name: feed(addon_xml("p1", "1", [("lib.x", "1.0", False)]),
                          addon_xml("p2", "1", [("lib.x", "2.0", False)]),
                          addon_xml("lib.x", "1.5"))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {}, set())
    assert ids(r, d.name) == ["lib.x", "p1"]
    assert r.problems == ["omega: dropped p2 (needs lib.x >= 2.0, s has 1.5)"]
