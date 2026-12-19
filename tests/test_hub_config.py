import json
import os

import pytest

from hub_fakes import *  # noqa: F401,F403
from hublib.config import ConfigError, hub_dirs, load_config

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
    ("owner contradicts another source's pick", "plugin.video.fen")])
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
