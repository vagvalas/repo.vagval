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
    else:
        raise AssertionError(mutation)


@pytest.mark.parametrize("mutation, message", [
    ("unknown kind", "kind"),
    ("pick in two sources", "plugin.video.umbrella"),
    ("owner names unknown source", "owners"),
    ("folder without github", "github"),
    ("bad source name 'Umbrella'", "name"),
    ("duplicate source name", "duplicate")])
def test_load_config_rejects(tmp_path, mutation, message):
    raw = _raw()
    _mutate(raw, mutation)
    p = tmp_path / "sources.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(str(p))
    assert message in str(exc.value)
