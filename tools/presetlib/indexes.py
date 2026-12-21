"""Which addon ids a Kodi tier can install: what Kodi bundles, the Hub's indexes for that tier, our own two indexes
and Kodi's official repository for that tier.

A preset may only name ids from these places (spec §6.2); the preset maker and the CI check both ask here.
"""
import os
from dataclasses import dataclass
from typing import Any, Dict, List

from hublib.config import Config, Tier, hub_dirs
from hublib.feeds import parse_index
from hublib.index import read_index
from hublib.kodiversion import overlap

# Our own indexes (repo root relative) and the source name each one gets.
OWN_INDEXES = ((("repo", "zips", "addons.xml"), "vagval:repo"), (("matrix", "zips", "addons.xml"), "vagval:matrix"))
BUILTIN = "builtin"
OFFICIAL = "official"


@dataclass(frozen=True)
class Available:
    tier: str
    sources: Dict[str, str]  # addon id -> "builtin", "hub:<dir>", "vagval:repo", "vagval:matrix" or "official"
    official_checked: bool  # False when Kodi's official index was not read (offline)


def tiers_for_range(config: Config, kodi_min: str, kodi_max: str) -> List[Tier]:
    """The tiers whose Kodi range overlaps kodi_min..kodi_max, in the order sources.json lists them."""
    return [t for t in config.tiers if overlap(t.minversion, t.maxversion, kodi_min, kodi_max) is not None]


def available_ids(repo_root: str, config: Config, tier: Tier, net: Any, offline: bool = False) -> Available:
    """Every id the tier can install, with where it comes from (the first place that has it, in the order: builtin,
    the tier's Hub dirs, repo/zips, matrix/zips, official). A Hub dir without an index yet adds nothing. Without
    offline, Kodi's official index for the tier is fetched through net; a FeedError propagates."""
    sources = {}  # type: Dict[str, str]
    for addon_id in sorted(config.builtin):
        sources.setdefault(addon_id, BUILTIN)
    hub = os.path.join(repo_root, "hub")
    for d in hub_dirs(config):
        if d.tier != tier.name:
            continue
        for addon_id in sorted(read_index(hub, d.name) or {}):
            sources.setdefault(addon_id, "hub:" + d.name)
    for parts, name in OWN_INDEXES:
        path = os.path.join(repo_root, *parts)
        if os.path.exists(path):
            with open(path, "rb") as fh:
                for addon_id in sorted(parse_index(fh.read())):
                    sources.setdefault(addon_id, name)
    if not offline:
        for addon_id in sorted(parse_index(net.fetch(tier.official))):
            sources.setdefault(addon_id, OFFICIAL)
    return Available(tier.name, sources, not offline)


def near_miss(available: Available, addon_id: str) -> str:
    """An available id that differs from addon_id only in case ("" when there is none)."""
    wanted = addon_id.lower()
    return next((a for a in sorted(available.sources) if a.lower() == wanted and a != addon_id), "")
