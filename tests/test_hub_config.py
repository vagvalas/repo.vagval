import json
import os
import xml.etree.ElementTree as ET

import pytest

from hub_fakes import *  # noqa: F401,F403
from hublib.config import ConfigError, hub_dirs, load_config
from hublib.feeds import parse_index
from hublib.index import read_index
from hublib.resolve import is_repository_addon

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "hub", "sources_small.json")


def _raw():
    with open(FIXTURE, encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def small_config_path():
    return FIXTURE


@pytest.fixture
def small_config(small_config_path):
    return load_config(small_config_path)


def test_load_config_reads_sources(small_config_path):
    cfg = load_config(small_config_path)
    assert cfg.sources[0].pick == ("plugin.video.umbrella",)
    assert cfg.sources[0].exclude == ("plugin.video.youtube",)
    assert cfg.owners == {"script.module.resolveurl": "umbrella"}
    assert cfg.base_url.endswith("/")
    assert [t.name for t in cfg.tiers] == ["nexus", "omega", "piers"]
    assert cfg.tiers[2].maxversion is None
    folder = cfg.sources[1]
    assert folder.kind == "folder"
    assert folder.dirs[0].info is None
    assert folder.github == "Tikipeter/Tikipeter.github.io"
    assert folder.folder == "packages"


def test_hub_dirs_split_by_tier(small_config):
    dirs = hub_dirs(small_config)
    assert [d.name for d in dirs] == [
        "umbrella-nexus-nexus", "umbrella-omega-omega", "umbrella-omega-piers",
        "tikipeter-main-nexus", "tikipeter-main-omega", "tikipeter-main-piers"]
    d = dirs[1]
    assert (d.minversion, d.maxversion) == ("20.90.0", "21.89.99")
    assert (d.source, d.sdir, d.tier) == ("umbrella", "omega", "omega")
    assert d.datadir == "https://example.org/omega/zips/"
    # nexus dir is clipped to the dir's own range inside the tier
    assert (dirs[0].minversion, dirs[0].maxversion) == ("19.90.0", "20.89.0")
    assert (dirs[2].minversion, dirs[2].maxversion) == ("21.90.0", None)


def _mutate(raw, mutation):
    s0, s1 = raw["sources"]
    if mutation == "unknown kind":
        s0["kind"] = "rss"
    elif mutation == "pick in two sources":
        s1["pick"] = ["plugin.video.umbrella"]
    elif mutation == "owner names unknown source":
        raw["owners"]["script.module.resolveurl"] = "nobody"
    elif mutation == "folder without github":
        del s1["github"]
    elif mutation == "bad source name 'Umbrella'":
        s0["name"] = "Umbrella"
    elif mutation == "duplicate source name":
        s1["name"] = "umbrella"
    elif mutation == "builtin not a list":
        raw["builtin"] = "script.module.pil"
    elif mutation == "builtin with a non-string id":
        raw["builtin"] = ["script.module.pil", 3]
    elif mutation == "builtin with an empty id":
        raw["builtin"] = ["script.module.pil", ""]
    elif mutation == "owner contradicts another source's pick":
        raw["owners"]["plugin.video.fen"] = "umbrella"
    elif mutation == "never not a list":
        raw["never"] = "repository.redwizard"
    elif mutation == "never with a non-string id":
        raw["never"] = ["repository.redwizard", 3]
    elif mutation == "never with an empty id":
        raw["never"] = ["repository.redwizard", " "]
    elif mutation == "pick on the never list":
        raw["never"] = ["repository.redwizard", "plugin.video.umbrella"]
    elif mutation == "user_agent empty":
        s0["user_agent"] = ""
    elif mutation == "user_agent blank":
        s0["user_agent"] = "   "
    elif mutation == "user_agent not a string":
        s0["user_agent"] = 21
    elif mutation == "user_agent null":
        s0["user_agent"] = None
    elif mutation == "user_agent with a line break":
        s0["user_agent"] = "Kodi/21.3\r\nX-Other: 1"
    else:
        raise AssertionError(mutation)


@pytest.mark.parametrize("mutation, message", [
    ("unknown kind", "kind"),
    ("pick in two sources", "plugin.video.umbrella"),
    ("owner names unknown source", "owners"),
    ("folder without github", "github"),
    ("bad source name 'Umbrella'", "name"),
    ("duplicate source name", "duplicate"),
    ("builtin not a list", "builtin"),
    ("builtin with a non-string id", "builtin"),
    ("builtin with an empty id", "builtin"),
    ("owner contradicts another source's pick", "plugin.video.fen"),
    ("never not a list", "never"),
    ("never with a non-string id", "never"),
    ("never with an empty id", "never"),
    ("pick on the never list", "plugin.video.umbrella"),
    ("user_agent empty", "user_agent"),
    ("user_agent blank", "user_agent"),
    ("user_agent not a string", "user_agent"),
    ("user_agent null", "user_agent"),
    ("user_agent with a line break", "user_agent")])
def test_load_config_rejects(tmp_path, mutation, message):
    raw = _raw()
    _mutate(raw, mutation)
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(str(p))
    assert message in str(exc.value)


def test_builtin_defaults_to_empty(small_config):
    assert small_config.builtin == frozenset()


def test_builtin_is_read_as_a_set(tmp_path):
    raw = _raw()
    raw["builtin"] = ["script.module.pil", "inputstream.adaptive", "script.module.pil"]
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    assert load_config(str(p)).builtin == frozenset(
        ["script.module.pil", "inputstream.adaptive"])


def test_never_defaults_to_empty(small_config):
    assert small_config.never == frozenset()


def test_never_is_read_as_a_set(tmp_path):
    raw = _raw()
    raw["never"] = ["repository.redwizard", "plugin.video.gratisred", "repository.redwizard"]
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    assert load_config(str(p)).never == frozenset(
        ["repository.redwizard", "plugin.video.gratisred"])


def test_user_agent_defaults_to_none(small_config):
    assert [s.user_agent for s in small_config.sources] == [None, None]


def test_user_agent_is_read_per_source(tmp_path):
    raw = _raw()
    raw["sources"][0]["user_agent"] = KODI_UA
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    cfg = load_config(str(p))
    assert cfg.sources[0].user_agent == KODI_UA
    assert cfg.sources[1].user_agent is None


def test_owner_that_is_the_picking_source_is_accepted(tmp_path):
    raw = _raw()
    raw["owners"]["plugin.video.fen"] = "tikipeter"
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    assert load_config(str(p)).owners["plugin.video.fen"] == "tikipeter"


def test_real_sources_json_is_consistent():
    cfg = load_config(os.path.join(REPO, "hub", "sources.json"))
    names = [s.name for s in cfg.sources]
    assert len(names) == len(set(names))
    assert hub_dirs(cfg)
    assert all(owner in names for owner in cfg.owners.values())
    assert cfg.builtin


# The owner's never list: these repos also serve piracy addons, YouTube forks or dead
# copies (installing one hands users that whole catalogue), and Gratis Red is piracy.
NEVER_LISTED = ("repository.redwizard", "repository.bugatsinho", "repository.magicoGR",
                "repository.umbrella", "repository.kodifitzwell", "plugin.video.gratisred")


def test_real_sources_json_keeps_the_never_list():
    cfg = load_config(os.path.join(REPO, "hub", "sources.json"))
    assert set(NEVER_LISTED) <= cfg.never  # load_config refuses a pick on it


def test_youtube_is_our_own_build():
    """Several developers' repos carry their own build under the official id; since 7.4.5 we serve ours, so no hub dir may list one."""
    cfg = load_config(os.path.join(REPO, "hub", "sources.json"))
    assert [s.name for s in cfg.sources if "plugin.video.youtube" in s.pick] == []
    for name in ("umbrella", "redwizard"):
        assert "plugin.video.youtube" in [s for s in cfg.sources if s.name == name][0].exclude
    hub = os.path.join(REPO, "hub")
    assert [d.name for d in hub_dirs(cfg) if "plugin.video.youtube" in (read_index(hub, d.name) or {})] == []
    with open(os.path.join(REPO, "matrix", "zips", "addons.xml"), "rb") as f:
        assert "plugin.video.youtube" in parse_index(f.read())


def test_greek_subs_is_our_own_build():
    """Bugatsinho's 2.0.14 downloads YIFY subtitles from an address that no longer gives them; ours uses the new one."""
    cfg = load_config(os.path.join(REPO, "hub", "sources.json"))
    hub = os.path.join(REPO, "hub")
    assert [d.name for d in hub_dirs(cfg) if "service.subtitles.greeksubs" in (read_index(hub, d.name) or {})] == []
    with open(os.path.join(REPO, "matrix", "zips", "addons.xml"), "rb") as f:
        assert "service.subtitles.greeksubs" in parse_index(f.read())
    with open(os.path.join(REPO, "matrix", "service.subtitles.greeksubs", "resources", "lib", "yifi.py"), encoding="utf-8") as f:
        assert "url = 'https://yifysubtitles.org/' + url" not in f.read()


def test_subtitles_gr_is_our_own_build_and_its_modules_stay_in_the_hub():
    """Twilight0's 4.4.0 with surer downloads; the modules it needs still come from Twilight0's repository."""
    cfg = load_config(os.path.join(REPO, "hub", "sources.json"))
    hub = os.path.join(REPO, "hub")
    listed = {d.name: set(read_index(hub, d.name) or {}) for d in hub_dirs(cfg)}
    assert [name for name, ids in listed.items() if "service.subtitles.subtitles.gr" in ids] == []
    with open(os.path.join(REPO, "matrix", "zips", "addons.xml"), "rb") as f:
        needed = {r.addon_id for r in parse_index(f.read())["service.subtitles.subtitles.gr"].requires if r.addon_id.startswith("script.module.")}
    assert len(needed) == 5
    for tier in ("nexus", "omega", "piers"):
        assert needed <= set().union(*(ids for name, ids in listed.items() if name.endswith("-" + tier)))


def test_generated_hub_indexes_list_no_never_id_and_only_picked_repository_addons():
    cfg = load_config(os.path.join(REPO, "hub", "sources.json"))
    source_of = {d.name: d.source for d in hub_dirs(cfg)}
    picks = {s.name: set(s.pick) for s in cfg.sources}
    hub = os.path.join(REPO, "hub")
    bad = []
    for name in sorted(os.listdir(hub)):
        path = os.path.join(hub, name, "addons.xml")
        if not os.path.isfile(path):
            continue
        with open(path, "rb") as f:
            entries = parse_index(f.read())
        for addon_id, entry in sorted(entries.items()):
            if addon_id in cfg.never or addon_id in NEVER_LISTED:
                bad.append("%s: %s is on the never list" % (name, addon_id))
            if is_repository_addon(entry) and \
                    addon_id not in picks.get(source_of.get(name, ""), ()):
                bad.append("%s: repository addon %s is not a pick of its source"
                           % (name, addon_id))
    assert bad == []


def test_released_repository_downloads_from_the_configured_addresses():
    """Kodi takes the zips' address (datadir) from the released repository addon, not from
    sources.json: after a source moves, only a new repository.vagval release brings it to
    users. Without one the hub lists addons whose download fails."""
    cfg = load_config(os.path.join(REPO, "hub", "sources.json"))
    configured = {d.name: d.datadir for d in hub_dirs(cfg)}
    root = ET.parse(os.path.join(REPO, "repo", "repository.vagval", "addon.xml")).getroot()
    released = {}
    for el in root.iter("dir"):
        info = el.findtext("info")
        if info.startswith(cfg.base_url):
            released[info[len(cfg.base_url):].split("/")[0]] = el.findtext("datadir")
    assert released
    assert {name: url for name, url in released.items() if name in configured} == {
        name: configured[name] for name in released if name in configured}
