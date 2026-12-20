import os

import pytest

import hub_fakes  # noqa: F401  (puts tools/ on sys.path)
from hub_fakes import FakeNet
from presets_fixtures import NET, build_repo_root

from hublib.config import load_config
from hublib.feeds import FeedError
from presetlib.indexes import Available, available_ids, near_miss, tiers_for_range


@pytest.fixture
def repo_root(tmp_path):
    return build_repo_root(str(tmp_path))


@pytest.fixture
def cfg(repo_root):
    return load_config(os.path.join(repo_root, "hub", "sources.json"))


@pytest.fixture
def omega(cfg):
    return next(t for t in cfg.tiers if t.name == "omega")


def test_tiers_for_range(repo_root):
    cfg = load_config(os.path.join(repo_root, "hub", "sources.json"))
    assert [t.name for t in tiers_for_range(cfg, "21.0.0", "21.89.99")] == ["omega"]
    assert [t.name for t in tiers_for_range(cfg, "21.90.0", "22.89.99")] == ["piers"]
    assert [t.name for t in tiers_for_range(cfg, "20.0.0", "21.89.99")] == ["nexus", "omega"]


def test_available_ids_union_of_builtin_hub_ours_and_official(repo_root, cfg, omega):
    a = available_ids(repo_root, cfg, omega, NET)
    assert a.tier == "omega"
    assert a.sources["plugin.video.umbrella"] == "hub:umbrella-omega-omega"
    assert a.sources["plugin.video.seren"] == "vagval:matrix"
    assert a.sources["skin.confluence"] == "official" and a.sources["skin.estuary"] == "builtin" and a.official_checked
    assert a.sources["plugin.video.alivegr"] == "hub:twilight0-main-omega"
    assert a.sources["repository.vagval"] == "vagval:repo"


def test_available_ids_reads_only_that_tiers_hub_dirs(repo_root, cfg):
    piers = next(t for t in cfg.tiers if t.name == "piers")
    a = available_ids(repo_root, cfg, piers, NET, offline=True)
    assert "plugin.video.umbrella" not in a.sources and "plugin.video.alivegr" not in a.sources
    assert a.sources["plugin.video.seren"] == "vagval:matrix"


def test_available_ids_offline_skips_the_official_index(repo_root, cfg, omega):
    net = FakeNet({})
    a = available_ids(repo_root, cfg, omega, net, offline=True)
    assert net.fetched == [] and not a.official_checked and "skin.confluence" not in a.sources


def test_an_unreadable_official_index_raises(repo_root, cfg, omega):
    with pytest.raises(FeedError):
        available_ids(repo_root, cfg, omega, FakeNet({}))


def test_near_miss_names_a_case_only_difference(repo_root, cfg, omega):
    assert near_miss(available_ids(repo_root, cfg, omega, NET), "plugin.video.AliveGR") == "plugin.video.alivegr"
    assert near_miss(available_ids(repo_root, cfg, omega, NET), "plugin.video.thecrew") == ""


def test_near_miss_of_a_plain_record():
    assert near_miss(Available("omega", {"Skin.X": "official", "skin.y": "builtin"}, True), "skin.x") == "Skin.X"
