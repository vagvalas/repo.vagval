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


def cfg(*sources, owners=None, overrides=(), builtin=(), never=None):
    kw = {"builtin": frozenset(builtin)}
    if never is not None:
        kw["never"] = frozenset(never)
    return Config("http://b/", (TIER,), dict(owners or {}), frozenset(overrides), tuple(sources),
                  **kw)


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
    # Nobody picks script.module.resolveurl, so the official copy decides (goal 7).
    s = source("alive", ["plugin.video.alivegr"])
    d = hdir("alive")
    feeds = {d.name: feed(addon_xml("plugin.video.alivegr", "1",
                                    [("script.module.resolveurl", "5.1.210", False)]),
                          addon_xml("script.module.resolveurl", "5.1.210"))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {"script.module.resolveurl": "5.1.157"}, set())
    assert all("script.module.resolveurl" not in src.pick for src in cfg(s).sources)
    assert r.placed == {}
    assert len(r.problems) == 1
    assert "dropped plugin.video.alivegr" in r.problems[0]
    assert "official has 5.1.157" in r.problems[0]


def test_resolve_owner_source_supplies_dep():
    t0 = source("twilight0", ["plugin.t"], dirs=("main", "libs"))
    sz = source("smrzips", [])
    dt, dz = hdir("twilight0", "main"), hdir("smrzips")
    feeds = {dt.name: feed(addon_xml("plugin.t", "1", [("script.module.resolveurl", None, False)])),
             hdir("twilight0", "libs").name: feed(addon_xml("script.module.resolveurl", "9.9")),
             dz.name: feed(addon_xml("script.module.resolveurl", "5.1.0"))}
    dirs = [dt, hdir("twilight0", "libs"), dz]
    r = resolve_tier(TIER, cfg(t0, sz, owners={"script.module.resolveurl": "smrzips"}),
                     dirs, feeds, {}, set())
    assert ids(r, dt.name) == ["plugin.t"]
    assert ids(r, dz.name) == ["script.module.resolveurl"]
    assert ids(r, hdir("twilight0", "libs").name) == []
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


def two_sources(order, a_feed, b_feed, a_pick, b_pick, owners=None):
    a, b = source("a", a_pick), source("b", b_pick)
    da, db = hdir("a"), hdir("b")
    feeds = {da.name: feed(*a_feed), db.name: feed(*b_feed)}
    srcs = [a, b] if order == "ab" else [b, a]
    return resolve_tier(TIER, cfg(*srcs, owners=owners), [da, db], feeds, {}, set())


def test_resolve_dep_that_is_other_sources_pick_comes_from_it_in_any_order():
    a_feed = [addon_xml("pa", "1", [("x", None, False)]), addon_xml("x", "1")]
    b_feed = [addon_xml("x", "9")]
    results = [two_sources(o, a_feed, b_feed, ["pa"], ["x"]) for o in ("ab", "ba")]
    for r in results:
        assert ids(r, "a-omega-omega") == ["pa"]
        assert [(e.addon_id, e.version) for e in r.placed["b-omega-omega"]] == [("x", "9")]
        assert r.problems == []
    flat = [{k: [(e.addon_id, e.version) for e in v] for k, v in r.placed.items()} for r in results]
    assert flat[0] == flat[1]
    assert results[0].problems == results[1].problems


def test_resolve_two_sources_offering_dep_keeps_first_with_note():
    a_feed = [addon_xml("p1", "1", [("lib", None, False)]), addon_xml("lib", "1")]
    b_feed = [addon_xml("p2", "1", [("lib", None, False)]), addon_xml("lib", "2")]
    r = two_sources("ab", a_feed, b_feed, ["p1"], ["p2"])
    assert [(e.addon_id, e.version) for e in r.placed["a-omega-omega"]] == [("lib", "1"), ("p1", "1")]
    assert ids(r, "b-omega-omega") == ["p2"]
    assert r.problems == ["omega: lib offered by a and b; kept a"]


def test_resolve_dep_only_first_source_offers_drops_second_pick():
    a_feed = [addon_xml("p1", "1", [("lib", None, False)]), addon_xml("lib", "1")]
    b_feed = [addon_xml("p2", "1", [("lib", None, False)])]
    r = two_sources("ab", a_feed, b_feed, ["p1"], ["p2"])
    assert ids(r, "a-omega-omega") == ["lib", "p1"]
    assert "b-omega-omega" not in r.placed
    assert r.problems == ["omega: dropped p2 (unresolvable dependency lib)"]


def test_resolve_explicit_pick_collision_is_reported():
    a_feed = [addon_xml("pa", "1", [("x", None, False)]), addon_xml("x", "1")]
    b_feed = [addon_xml("x", "9")]
    r = two_sources("ab", a_feed, b_feed, ["pa"], ["x"], owners={"x": "a"})
    assert [(e.addon_id, e.version) for e in r.placed["a-omega-omega"]] == [("pa", "1"), ("x", "1")]
    assert "b-omega-omega" not in r.placed
    assert r.problems == ["omega: x picked from b but already placed from a; kept a"]


def test_resolve_dep_of_dep_resolves_from_parent_source():
    t0 = source("twilight0", ["plugin.t"])
    sz = source("smrzips", [])
    dt, dz = hdir("twilight0"), hdir("smrzips")
    feeds = {dt.name: feed(addon_xml("plugin.t", "1", [("script.module.resolveurl", None, False)])),
             dz.name: feed(addon_xml("script.module.resolveurl", "5", [("lib.z", None, False)]),
                           addon_xml("lib.z", "1"))}
    r = resolve_tier(TIER, cfg(t0, sz, owners={"script.module.resolveurl": "smrzips"}),
                     [dt, dz], feeds, {}, set())
    assert ids(r, dt.name) == ["plugin.t"]
    assert ids(r, dz.name) == ["lib.z", "script.module.resolveurl"]
    assert r.problems == []


def test_resolve_pick_not_found_reported():
    s = source("s", ["missing"])
    d = hdir("s")
    r = resolve_tier(TIER, cfg(s), [d], {d.name: feed()}, {}, set())
    assert r.placed == {}
    assert r.problems == ["omega: missing not found in s"]


def test_resolve_optional_requirement_not_followed():
    s = source("s", ["p"])
    d = hdir("s")
    feeds = {d.name: feed(addon_xml("p", "1", [("opt.dep", None, True)]))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {}, set())
    assert ids(r, d.name) == ["p"]
    assert r.problems == []


def test_resolve_official_checked_before_guard():
    s = source("s", ["p"])
    d = hdir("s")
    feeds = {d.name: feed(addon_xml("p", "1", [("script.module.requests", None, False)]))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {"script.module.requests": "2.31.0"},
                     {"script.module.requests"})
    assert ids(r, d.name) == ["p"]
    assert r.problems == []


def test_resolve_builtin_dep_left_to_kodi():
    # script.module.pil ships with Kodi (addon-manifest.xml), not in the official index
    s = source("tiki", ["plugin.video.fen"])
    d = hdir("tiki")
    feeds = {d.name: feed(addon_xml("plugin.video.fen", "4.0.50",
                                    [("script.module.pil", None, False),
                                     ("script.module.requests", "2.19.1", False)]))}
    official = {"script.module.requests": "2.31.0"}
    r = resolve_tier(TIER, cfg(s, builtin=["script.module.pil"]), [d], feeds, official, set())
    assert ids(r, d.name) == ["plugin.video.fen"]
    assert r.problems == []

    r = resolve_tier(TIER, cfg(s), [d], feeds, official, set())
    assert r.placed == {}
    assert r.problems == [
        "omega: dropped plugin.video.fen (unresolvable dependency script.module.pil)"]


def test_resolve_builtin_dep_never_listed_even_if_a_source_has_it():
    s = source("s", ["p"])
    d = hdir("s")
    feeds = {d.name: feed(addon_xml("p", "1", [("script.module.pil", "1.1.7", False)]),
                          addon_xml("script.module.pil", "9.9.9"))}
    r = resolve_tier(TIER, cfg(s, builtin=["script.module.pil"]), [d], feeds, {}, set())
    assert ids(r, d.name) == ["p"]
    assert r.problems == []


def test_resolve_dep_picked_by_other_source_beats_older_official():
    # A pick is a human choice over the official copy, for dependencies too.
    a_feed = [addon_xml("pa", "1", [("x", "2.0", False)])]
    b_feed = [addon_xml("x", "2.1")]
    for order in ("ab", "ba"):
        a, b = source("a", ["pa"]), source("b", ["x"])
        da, db = hdir("a"), hdir("b")
        feeds = {da.name: feed(*a_feed), db.name: feed(*b_feed)}
        srcs = [a, b] if order == "ab" else [b, a]
        r = resolve_tier(TIER, cfg(*srcs), [da, db], feeds, {"x": "1.0"}, set())
        assert ids(r, da.name) == ["pa"]
        assert [(e.addon_id, e.version) for e in r.placed[db.name]] == [("x", "2.1")]
        assert r.problems == []


def test_resolve_dep_picked_by_same_source_beats_older_official():
    s = source("jm", ["plugin.tmdb", "script.module.jm"])
    d = hdir("jm")
    feeds = {d.name: feed(addon_xml("plugin.tmdb", "6", [("script.module.jm", "0.2.40", False),
                                                         ("script.module.requests", None, False)]),
                          addon_xml("script.module.jm", "0.2.41"),
                          addon_xml("script.module.requests", "9.9"))}
    official = {"script.module.jm": "0.2.28", "script.module.requests": "2.31.0"}
    r = resolve_tier(TIER, cfg(s), [d], feeds, official, set())
    assert ids(r, d.name) == ["plugin.tmdb", "script.module.jm"]  # never their requests copy
    assert r.problems == []


def test_resolve_picked_dep_missing_from_its_picker_falls_back_to_official():
    a, b = source("a", ["pa"]), source("b", ["x"])
    da, db = hdir("a"), hdir("b")
    feeds = {da.name: feed(addon_xml("pa", "1", [("x", "1.0", False)])), db.name: feed()}
    r = resolve_tier(TIER, cfg(a, b), [da, db], feeds, {"x": "1.5"}, set())
    assert ids(r, da.name) == ["pa"]
    assert db.name not in r.placed
    assert r.problems == ["omega: x not found in b"]


def test_resolve_picked_dep_still_guarded():
    a, b = source("a", ["pa"]), source("b", ["x"])
    da, db = hdir("a"), hdir("b")
    feeds = {da.name: feed(addon_xml("pa", "1", [("x", None, False)])),
             db.name: feed(addon_xml("x", "2"))}
    r = resolve_tier(TIER, cfg(a, b), [da, db], feeds, {"x": "1"}, {"x"})
    assert r.placed == {}
    assert r.problems == ["omega: x refused: served by repository.vagval",
                          "omega: dropped pa (needs x, which is served by repository.vagval)"]


# ---------------------------------------------------------------- never-listed / repository deps

def test_resolve_repository_dependency_nobody_picks_is_refused():
    # Red Light importing repository.redwizard must never list that repository.
    s = source("redwizard", ["plugin.video.redlight"])
    d = hdir("redwizard")
    feeds = {d.name: feed(addon_xml("plugin.video.redlight", "3.3.9",
                                    [("repository.redwizard", None, False)]),
                          addon_xml("repository.redwizard", "1.2.2"))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {}, set())
    assert r.placed == {}
    assert r.problems == [
        "omega: repository.redwizard refused: a repository addon is listed only as an "
        "explicit pick",
        "omega: dropped plugin.video.redlight (needs repository.redwizard, a repository "
        "addon nobody picks)"]


def test_resolve_repository_dependency_named_in_owners_is_still_refused():
    s = source("bug", ["plugin.b"])
    d = hdir("bug")
    feeds = {d.name: feed(addon_xml("plugin.b", "1", [("repository.bug", None, False)]),
                          addon_xml("repository.bug", "2.8"))}
    r = resolve_tier(TIER, cfg(s, owners={"repository.bug": "bug"}), [d], feeds, {}, set())
    assert r.placed == {}
    assert "omega: dropped plugin.b (needs repository.bug, a repository addon nobody picks)" \
        in r.problems


def test_resolve_repository_dependency_by_extension_point_is_refused():
    repo = (b'<addon id="repo.dev" version="1" name="r" provider-name="t">'
            b'<extension point="xbmc.addon.repository"><dir><info>i</info>'
            b'<datadir>d</datadir></dir></extension></addon>')
    s = source("dev", ["plugin.d"])
    d = hdir("dev")
    feeds = {d.name: feed(addon_xml("plugin.d", "1", [("repo.dev", None, False)]), repo)}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {}, set())
    assert r.placed == {}
    assert "omega: dropped plugin.d (needs repo.dev, a repository addon nobody picks)" \
        in r.problems


def test_resolve_repository_dependency_that_its_source_picks_is_placed():
    s = source("twilight0", ["plugin.t", "repository.t"])
    d = hdir("twilight0")
    feeds = {d.name: feed(addon_xml("plugin.t", "1", [("repository.t", "2.0", False)]),
                          addon_xml("repository.t", "2.0.2"))}
    r = resolve_tier(TIER, cfg(s), [d], feeds, {}, set())
    assert ids(r, d.name) == ["plugin.t", "repository.t"]
    assert r.problems == []


def test_resolve_never_listed_dependency_is_refused_even_if_official_has_it():
    s = source("bug", ["plugin.b"])
    d = hdir("bug")
    feeds = {d.name: feed(addon_xml("plugin.b", "1", [("plugin.video.gratisred", None, False)]),
                          addon_xml("plugin.video.gratisred", "2.2.1"))}
    for official in ({}, {"plugin.video.gratisred": "2.2.1"}):
        r = resolve_tier(TIER, cfg(s, never=["plugin.video.gratisred"]), [d], feeds,
                         official, set())
        assert r.placed == {}
        assert r.problems == [
            "omega: plugin.video.gratisred refused: on the never list",
            "omega: dropped plugin.b (needs plugin.video.gratisred, which is on the never "
            "list)"]


def test_resolve_never_listed_pick_is_refused():
    # load_config already refuses such a config; the resolver refuses it anyway.
    s = source("red", ["plugin.video.gratisred"])
    d = hdir("red")
    feeds = {d.name: feed(addon_xml("plugin.video.gratisred", "2.2.1"))}
    r = resolve_tier(TIER, cfg(s, never=["plugin.video.gratisred"]), [d], feeds, {}, set())
    assert r.placed == {}
    assert r.problems == ["omega: plugin.video.gratisred refused: on the never list"]
