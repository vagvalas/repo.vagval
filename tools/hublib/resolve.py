"""Decide which upstream addons go into which hub dir of a tier."""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .config import Config, HubDir, Tier
from .feeds import AddonEntry
from .kodiversion import at_least, compare

_BUILTIN_PREFIXES = ("xbmc.", "kodi.")

# (hub dir name, entry, source name)
_Found = Tuple[str, AddonEntry, str]


@dataclass
class TierResult:
    placed: Dict[str, List[AddonEntry]] = field(default_factory=dict)
    problems: List[str] = field(default_factory=list)


class _Drop(Exception):
    pass


def resolve_tier(tier: Tier, config: Config, dirs: List[HubDir],
                 feeds: Dict[str, Dict[str, AddonEntry]],
                 official: Dict[str, str], own_ids: Set[str]) -> TierResult:
    result = TierResult()
    placed_by = {}  # type: Dict[str, Tuple[str, AddonEntry]]  # id -> (source, entry)
    sources = {s.name: s for s in config.sources}

    def refused(addon_id: str) -> str:
        return "%s: %s refused: served by repository.vagval" % (tier.name, addon_id)

    def guarded(addon_id: str) -> bool:
        return addon_id in own_ids and addon_id not in config.overrides

    def find(source: str, addon_id: str) -> Optional[_Found]:
        best = None  # type: Optional[_Found]
        for d in dirs:
            if d.source != source:
                continue
            entry = feeds.get(d.name, {}).get(addon_id)
            if entry is not None and (best is None
                                      or compare(entry.version, best[1].version) > 0):
                best = (d.name, entry, source)
        return best

    def closure(source: str, pick: _Found) -> Tuple[List[_Found], List[str]]:
        """Entries to place for this pick, plus notes to report if it succeeds."""
        found = [pick]  # type: List[_Found]
        notes = []  # type: List[str]
        visited = {pick[1].addon_id}  # type: Set[str]
        todo = [pick[1]]
        while todo:
            entry = todo.pop()
            for req in entry.requires:
                dep = req.addon_id
                if req.optional or dep.startswith(_BUILTIN_PREFIXES):
                    continue
                if guarded(dep):
                    result.problems.append(refused(dep))
                    raise _Drop("needs %s, which is served by repository.vagval" % dep)
                if dep in official:
                    if at_least(official[dep], req.version):
                        continue
                    raise _Drop("needs %s >= %s, official has %s"
                                % (dep, req.version, official[dep]))
                owner = config.owners.get(dep)
                if owner is not None:
                    supplier = owner
                elif dep not in sources[source].exclude:
                    supplier = source
                else:
                    raise _Drop("unresolvable dependency %s" % dep)
                prior = placed_by.get(dep)
                if prior is not None:
                    if not at_least(prior[1].version, req.version):
                        raise _Drop("needs %s >= %s, %s has %s"
                                    % (dep, req.version, prior[0], prior[1].version))
                    if prior[0] != supplier:
                        notes.append("%s: %s offered by %s and %s; kept %s"
                                     % (tier.name, dep, prior[0], supplier, prior[0]))
                    continue
                hit = find(supplier, dep)
                if hit is None:
                    raise _Drop("unresolvable dependency %s" % dep)
                if not at_least(hit[1].version, req.version):
                    raise _Drop("needs %s >= %s, %s has %s"
                                % (dep, req.version, supplier, hit[1].version))
                if dep not in visited:
                    visited.add(dep)
                    found.append(hit)
                    todo.append(hit[1])
        return found, notes

    for src in config.sources:
        for pick_id in src.pick:
            pick = find(src.name, pick_id)
            if pick is None:
                result.problems.append("%s: %s not found in %s" % (tier.name, pick_id, src.name))
                continue
            if guarded(pick_id):
                result.problems.append(refused(pick_id))
                continue
            try:
                found, notes = closure(src.name, pick)
            except _Drop as e:
                result.problems.append("%s: dropped %s (%s)" % (tier.name, pick_id, e))
                continue
            result.problems.extend(n for n in notes if n not in result.problems)
            for hub_dir, entry, owner in found:
                if entry.addon_id in placed_by:
                    continue
                placed_by[entry.addon_id] = (owner, entry)
                result.placed.setdefault(hub_dir, []).append(entry)
    for entries in result.placed.values():
        entries.sort(key=lambda e: e.addon_id)
    return result
