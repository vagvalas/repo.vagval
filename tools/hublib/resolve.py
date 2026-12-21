"""Decide which upstream addons go into which hub dir of a tier."""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .config import Config, HubDir, Tier
from .feeds import AddonEntry, Requirement
from .kodiversion import at_least, compare

_BUILTIN_PREFIXES = ("xbmc.", "kodi.")
_REPOSITORY_POINT = "xbmc.addon.repository"


def left_to_kodi(req: Requirement, config: Config) -> bool:
    """Optional imports, xbmc.* / kodi.* and Kodi-bundled ids are never resolved."""
    return (req.optional or req.addon_id.startswith(_BUILTIN_PREFIXES)
            or req.addon_id in config.builtin)


def is_repository_addon(entry: AddonEntry) -> bool:
    """A repository addon: installing it hands users every addon its dirs serve."""
    return entry.addon_id.startswith("repository.") or any(
        e.get("point") == _REPOSITORY_POINT for e in entry.element.findall("extension"))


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

    seen = set()  # type: Set[str]

    def add_problem(msg: str) -> None:
        if msg not in seen:
            seen.add(msg)
            result.problems.append(msg)

    def refused(addon_id: str) -> str:
        return "%s: %s refused: served by repository.vagval" % (tier.name, addon_id)

    def never_listed(addon_id: str) -> str:
        return "%s: %s refused: on the never list" % (tier.name, addon_id)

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

    pick_owner = {}  # type: Dict[str, str]  # explicit picks act as implicit owners
    for src in config.sources:
        for pick_id in src.pick:
            pick_owner.setdefault(pick_id, src.name)

    def closure(source: str, pick: _Found) -> Tuple[List[_Found], List[str]]:
        """Entries to place for this pick, plus notes to report if it succeeds."""
        found = [pick]  # type: List[_Found]
        notes = []  # type: List[str]
        visited = {pick[1].addon_id: pick[1]}  # type: Dict[str, AddonEntry]
        todo = [(pick[1], source)]  # (entry, source that supplied it)
        while todo:
            entry, parent = todo.pop()
            for req in entry.requires:
                dep = req.addon_id
                if left_to_kodi(req, config):
                    continue
                if dep in config.never:  # refused everywhere, even if official has it
                    add_problem(never_listed(dep))
                    raise _Drop("needs %s, which is on the never list" % dep)
                # An explicit pick is a human choice over the official copy, for
                # dependencies too: take it from its source (owners still breaks a
                # tie) before the official check, if that source offers it here.
                supplier = None  # type: Optional[str]
                if dep in pick_owner:
                    supplier = config.owners.get(dep) or pick_owner[dep]
                    if find(supplier, dep) is None:
                        supplier = None
                if supplier is not None:
                    if guarded(dep):
                        add_problem(refused(dep))
                        raise _Drop("needs %s, which is served by repository.vagval" % dep)
                else:
                    if dep in official:
                        if at_least(official[dep], req.version):
                            continue
                        raise _Drop("needs %s >= %s, official has %s"
                                    % (dep, req.version, official[dep]))
                    if guarded(dep):
                        add_problem(refused(dep))
                        raise _Drop("needs %s, which is served by repository.vagval" % dep)
                    supplier = config.owners.get(dep) or pick_owner.get(dep)
                    if supplier is None:
                        if dep in sources[parent].exclude:
                            raise _Drop("unresolvable dependency %s" % dep)
                        supplier = parent
                if dep in visited:
                    have, have_src = visited[dep], supplier
                else:
                    prior = placed_by.get(dep)
                    hit = find(supplier, dep)
                    if prior is not None and prior[0] != supplier:
                        if hit is None:
                            raise _Drop("unresolvable dependency %s" % dep)
                        notes.append("%s: %s offered by %s and %s; kept %s"
                                     % (tier.name, dep, prior[0], supplier, prior[0]))
                        have, have_src = prior[1], prior[0]
                    elif prior is not None:
                        have, have_src = prior[1], prior[0]
                    elif hit is None:
                        raise _Drop("unresolvable dependency %s" % dep)
                    else:
                        # A repository addon is listed only as an explicit pick of
                        # the source it comes from, never pulled in as a dependency.
                        if dep not in pick_owner and is_repository_addon(hit[1]):
                            add_problem("%s: %s refused: a repository addon is listed "
                                        "only as an explicit pick" % (tier.name, dep))
                            raise _Drop("needs %s, a repository addon nobody picks" % dep)
                        have, have_src = hit[1], supplier
                        visited[dep] = hit[1]
                        found.append(hit)
                        todo.append((hit[1], supplier))
                if not at_least(have.version, req.version):
                    raise _Drop("needs %s >= %s, %s has %s"
                                % (dep, req.version, have_src, have.version))
        return found, notes

    for src in config.sources:
        for pick_id in src.pick:
            if pick_id in config.never:  # load_config refuses this; never list it anyway
                add_problem(never_listed(pick_id))
                continue
            pick = find(src.name, pick_id)
            if pick is None:
                add_problem("%s: %s not found in %s" % (tier.name, pick_id, src.name))
                continue
            if guarded(pick_id):
                add_problem(refused(pick_id))
                continue
            prior = placed_by.get(pick_id)
            if prior is not None and prior[0] != src.name:
                add_problem("%s: %s picked from %s but already placed from %s; kept %s"
                            % (tier.name, pick_id, src.name, prior[0], prior[0]))
                continue
            try:
                found, notes = closure(src.name, pick)
            except _Drop as e:
                add_problem("%s: dropped %s (%s)" % (tier.name, pick_id, e))
                continue
            for n in notes:
                add_problem(n)
            for hub_dir, entry, owner in found:
                if entry.addon_id in placed_by:
                    continue
                placed_by[entry.addon_id] = (owner, entry)
                result.placed.setdefault(hub_dir, []).append(entry)
    for entries in result.placed.values():
        entries.sort(key=lambda e: e.addon_id)
    return result
