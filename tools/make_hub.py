#!/usr/bin/env python3
"""VagVal Hub: write hub/<dir>/addons.xml indexes that link other developers' addons.

    python tools/make_hub.py update --sources hub/sources.json --hub hub --repo-root .
    python tools/make_hub.py release --sources hub/sources.json [--hub hub] \\
        --addon repo/repository.vagval/addon.xml --version 1.5 [--base-url URL] [--output PATH]

`update` writes only under the hub folder. A source that misbehaves keeps its last
good index; problems and failing sources are reported, not fatal (exit 0). A config
error or an unreadable official Kodi index exits 2, the latter before anything is
written.

`release` is run by hand, after `update`: it rewrites repository.vagval's addon.xml
with one hub <dir> per hub dir and the given version (in place, or to --output).
It refuses (exit 2, nothing written) unless every hub dir has a valid index and
md5 under --hub. --base-url writes a local-test variant whose vagval.com URLs
point at that server instead. Afterwards run _repo_generator.py and review the diff.
"""
import argparse
import functools
import os
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hublib.config import Config, ConfigError, HubDir, Source, hub_dirs, load_config  # noqa: E402
from hublib.feeds import (AddonEntry, FeedError, Net, addon_xml_from_zip,  # noqa: E402
                          newest_zip, parse_addon_xml, parse_index)
from hublib.index import (InvalidIndex, md5_hex, read_index, render_index,  # noqa: E402
                          validate_index, write_index)
from hublib.repoaddon import render_repository_addon  # noqa: E402
from hublib.kodiversion import at_least, compare  # noqa: E402
from hublib.resolve import left_to_kodi, resolve_tier  # noqa: E402

Entries = Dict[str, AddonEntry]

OWN_INDEXES = (("repo", "zips", "addons.xml"), ("matrix", "zips", "addons.xml"))
REPOSITORY_ADDON = ("repo", "repository.vagval", "addon.xml")
HUB_DIR_NAME = re.compile(r"[a-z0-9]+-[a-z0-9]+-[a-z0-9]+")  # source-dir-tier


@dataclass
class UpdateReport:
    changes: List[str] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    failed_sources: List[str] = field(default_factory=list)
    unreleased: List[str] = field(default_factory=list)
    changed_dirs: List[str] = field(default_factory=list)
    emptied: List[str] = field(default_factory=list)  # released but not configured


def own_ids(repo_root: str) -> Set[str]:
    """Ids repository.vagval serves itself; the hub must never serve copies of them."""
    ids = set()  # type: Set[str]
    for parts in OWN_INDEXES:
        path = os.path.join(repo_root, *parts)
        if os.path.exists(path):
            with open(path, "rb") as f:
                ids.update(parse_index(f.read()))
    return ids


def released_dirs(addon_xml: bytes, hub_base_url: str) -> Set[str]:
    """Hub dir names that the repository addon already lists."""
    names = set()  # type: Set[str]
    for d in ET.fromstring(addon_xml).iter("dir"):
        info = (d.findtext("info") or "").strip()
        if info.startswith(hub_base_url):
            names.add(info[len(hub_base_url):].split("/")[0])
    return names


def _zip_url(datadir: str, entry: AddonEntry) -> str:
    rel = entry.path or "%s/%s-%s.zip" % (entry.addon_id, entry.addon_id, entry.version)
    return datadir.rstrip("/") + "/" + rel


def _official(config: Config, net) -> Dict[str, Dict[str, str]]:
    out = {}  # type: Dict[str, Dict[str, str]]
    for tier in config.tiers:
        try:
            entries = parse_index(net.fetch(tier.official))
        except FeedError as e:
            print("make_hub: official index for %s failed, nothing written: %s"
                  % (tier.name, e), file=sys.stderr)
            raise SystemExit(2)
        out[tier.name] = {i: entry.version for i, entry in entries.items()}
    return out


def _folder_entries(source: Source, datadir: str, last: List[Entries], net) -> Entries:
    pick = source.pick[0]
    newest = newest_zip(net.list_folder(source.github, source.folder), pick)
    if newest is None:
        raise FeedError("no %s zip in %s/%s" % (pick, source.github, source.folder))
    filename = newest[0]
    for entries in last:
        old = entries.get(pick)
        if old is not None and old.path == filename:
            return {pick: old}
    data = net.fetch(datadir.rstrip("/") + "/" + filename, user_agent=source.user_agent)
    entry = parse_addon_xml(addon_xml_from_zip(data, pick), path=filename)
    if entry.addon_id != pick:
        raise FeedError("%s declares %s, expected %s" % (filename, entry.addon_id, pick))
    return {pick: entry}


def _source_feeds(source: Source, mine: List[HubDir], last: Dict[str, Entries],
                  net) -> Dict[str, Entries]:
    """Feeds per hub dir of one source; each source dir is fetched once. Raises FeedError."""
    feeds = {}  # type: Dict[str, Entries]
    for sdir in source.dirs:
        targets = [d for d in mine if d.sdir == sdir.name]
        if not targets:
            continue
        if source.kind == "feed":
            entries = parse_index(net.fetch(sdir.info, user_agent=source.user_agent))
        else:
            entries = _folder_entries(source, sdir.datadir,
                                      [last[d.name] for d in mine], net)
        for d in targets:
            feeds[d.name] = entries
    return feeds


def _check_zips(d: HubDir, entries: List[AddonEntry], last: Entries,
                status: Callable[[str], str], problems: List[str]) -> List[AddonEntry]:
    """Keep entries whose zip answers. An inconclusive check (timeout, 5xx, 429, or a
    redirect to another host, which is not followed) counts as ok for placement: the new
    entry stays, so a transient error never downgrades or drops anything, nor makes the
    consistency pass drop a dependent. Only a missing zip (404/410) falls back to the
    last good entry while that zip still answers, else drops."""
    kept = []  # type: List[AddonEntry]
    for entry in entries:
        url = _zip_url(d.datadir, entry)
        state = status(url)
        if state != "missing":
            kept.append(entry)
            if state == "unknown":
                problems.append("%s %s: zip check inconclusive, kept %s"
                                % (entry.addon_id, entry.version, entry.version))
            continue
        old = last.get(entry.addon_id)
        old_state = "missing"
        if old is not None and _zip_url(d.datadir, old) != url:
            old_state = status(_zip_url(d.datadir, old))
        if old is not None and old_state != "missing":
            kept.append(old)
            problems.append("%s %s: zip missing, kept %s%s"
                            % (entry.addon_id, entry.version, old.version,
                               "" if old_state == "ok" else " (its zip check inconclusive)"))
        else:
            problems.append("%s: zip missing, dropped" % entry.addon_id)
    return kept


def _unmet(entry: AddonEntry, have: Dict[str, str], official: Dict[str, str],
           config: Config) -> Optional[str]:
    """The first requirement of entry this tier can't satisfy, as 'needs ...', or None."""
    for req in entry.requires:
        if left_to_kodi(req, config):
            continue
        dep = req.addon_id
        if dep in have:
            if at_least(have[dep], req.version):
                continue
        elif dep in official and at_least(official[dep], req.version):
            continue
        return "needs %s >= %s" % (dep, req.version) if req.version else "needs %s" % dep
    return None


def _consistent(kept: Dict[str, List[AddonEntry]], fixed: Dict[str, List[AddonEntry]],
                official: Dict[str, str], config: Config,
                problems: List[str]) -> Dict[str, List[AddonEntry]]:
    """Drop, until nothing changes, every entry in kept with a requirement that neither
    an entry of this tier (kept, or fixed: the files of failed sources, which stay as
    they are) nor, for ids not listed in the tier, the official index satisfies."""
    changed = True
    while changed:
        changed = False
        have = {}  # type: Dict[str, str]  # id -> highest version listed in the tier
        for entries in list(kept.values()) + list(fixed.values()):
            for e in entries:
                if e.addon_id not in have or compare(e.version, have[e.addon_id]) > 0:
                    have[e.addon_id] = e.version
        for entries in kept.values():
            for entry in list(entries):
                why = _unmet(entry, have, official, config)
                if why is not None:
                    entries.remove(entry)
                    problems.append("%s: dropped (%s, not available)" % (entry.addon_id, why))
                    changed = True
    return kept


def _failed_source_files(hub_root: str, mine: List[HubDir],
                         last_good: Dict[str, Optional[Entries]], unreadable: Set[str],
                         problems: List[str]) -> List[Tuple[HubDir, List[AddonEntry], bytes]]:
    """What a failed source writes. A readable index is written back byte for byte, so
    write_index only repairs a missing or stale md5. A missing or unreadable index becomes
    the empty one: Kodi refreshes the whole repository addon at once, so every hub dir
    needs a valid index and md5."""
    out = []  # type: List[Tuple[HubDir, List[AddonEntry], bytes]]
    for d in mine:
        entries = last_good[d.name]
        if d.name in unreadable:
            problems.append("%s: unreadable index replaced with an empty one" % d.name)
        elif entries is not None:
            with open(os.path.join(hub_root, d.name, "addons.xml"), "rb") as f:
                out.append((d, list(entries.values()), f.read()))
            continue
        out.append((d, [], render_index([])))
    return out


def _changes(old: Entries, new: List[AddonEntry]) -> Set[str]:
    now = {e.addon_id: e.version for e in new}
    out = set()  # type: Set[str]
    for addon_id in set(old) | set(now):
        if addon_id not in now:
            out.add("%s removed" % addon_id)
        elif addon_id not in old:
            out.add("%s new" % addon_id)
        elif old[addon_id].version != now[addon_id]:
            out.add("%s %s → %s" % (addon_id, old[addon_id].version, now[addon_id]))
    return out


def _released(repo_root: str, hub_base_url: str, problems: List[str]) -> Set[str]:
    path = os.path.join(repo_root, *REPOSITORY_ADDON)
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                return released_dirs(f.read(), hub_base_url)
        except ET.ParseError as e:
            problems.append("repository addon unreadable: %s" % e)
    return set()


def run_update(config: Config, hub_root: str, repo_root: str, net) -> UpdateReport:
    official = _official(config, net)  # SystemExit(2) before anything is written
    own = own_ids(repo_root)
    dirs = hub_dirs(config)
    report = UpdateReport()
    problems = []  # type: List[str]

    # Last good index per hub dir: None = no file yet; unreadable files count as {}.
    last_good = {}  # type: Dict[str, Optional[Entries]]
    unreadable = set()  # type: Set[str]
    for d in dirs:
        try:
            last_good[d.name] = read_index(hub_root, d.name)
        except FeedError as e:
            problems.append("%s: last index unreadable (%s)" % (d.name, e))
            last_good[d.name] = {}
            unreadable.add(d.name)
    last = {name: entries or {} for name, entries in last_good.items()}

    failed = []  # type: List[str]
    feeds = {}  # type: Dict[str, Entries]
    for source in config.sources:
        mine = [d for d in dirs if d.source == source.name]
        why = None  # type: Optional[str]
        try:
            feeds.update(_source_feeds(source, mine, last, net))
        except FeedError as e:
            why = str(e)
        except Exception as e:  # one odd feed must never stall all sources
            why = "unexpected %s: %s" % (type(e).__name__, e)
        if why is not None:
            failed.append(source.name)
            problems.append("%s: source failed: %s" % (source.name, why))
            for d in mine:
                feeds[d.name] = last[d.name]

    placed = {}  # type: Dict[str, List[AddonEntry]]
    for tier in config.tiers:
        result = resolve_tier(tier, config, [d for d in dirs if d.tier == tier.name],
                              feeds, official[tier.name], own)
        placed.update(result.placed)
        problems.extend(result.problems)

    checked = {}  # type: Dict[Tuple[str, Optional[str]], str]
    agents = {s.name: s.user_agent for s in config.sources}

    def url_status(url: str, user_agent: Optional[str]) -> str:
        if (url, user_agent) not in checked:
            checked[(url, user_agent)] = net.url_status(url, user_agent=user_agent)
        return checked[(url, user_agent)]

    final = {}  # type: Dict[str, List[AddonEntry]]
    for tier in config.tiers:
        tier_dirs = [d for d in dirs if d.tier == tier.name]
        kept = {d.name: _check_zips(d, placed.get(d.name, []), last[d.name],
                                    functools.partial(url_status,
                                                      user_agent=agents[d.source]),
                                    problems)
                for d in tier_dirs if d.source not in failed}
        fixed = {d.name: list(last[d.name].values())
                 for d in tier_dirs if d.source in failed}
        final.update(_consistent(kept, fixed, official[tier.name], config, problems))

    changes = set()  # type: Set[str]
    for source in config.sources:
        mine = [d for d in dirs if d.source == source.name]
        rendered = []  # type: List[Tuple[HubDir, List[AddonEntry], bytes]]
        if source.name not in failed:
            try:
                for d in mine:
                    entries = final[d.name]
                    data = render_index(entries)
                    validate_index(data)
                    rendered.append((d, entries, data))
            except InvalidIndex as e:
                failed.append(source.name)
                problems.append("%s: invalid index for %s (%s); kept the old indexes"
                                % (source.name, d.name, e))
        if source.name in failed:
            rendered = _failed_source_files(hub_root, mine, last_good, unreadable, problems)
        for d, entries, data in rendered:
            if write_index(hub_root, d.name, data):
                report.changed_dirs.append(d.name)
            changes |= _changes(last[d.name], entries)

    # A dir the repository addon still lists but the config dropped must keep a valid
    # index until the next release removes it: Kodi refreshes every listed dir at once.
    released = _released(repo_root, config.base_url, problems)
    configured = set(d.name for d in dirs)
    for name in sorted(released - configured):
        if not HUB_DIR_NAME.fullmatch(name):
            problems.append("repository addon lists hub dir %r: not a hub dir name, "
                            "not written" % name)
            continue
        report.emptied.append(name)
        if write_index(hub_root, name, render_index([])):
            report.changed_dirs.append(name)
            changes.add("%s: emptied (not configured)" % name)

    report.changes = sorted(changes)
    report.failed_sources = failed
    report.unreleased = [d.name for d in dirs if d.name not in released]
    report.problems = list(dict.fromkeys(problems))
    return report


def render_summary(report: UpdateReport) -> str:
    lines = ["## VagVal Hub update", ""]
    for title, items in (("Updated", report.changes),
                         ("Problems", report.problems),
                         ("Failing sources", report.failed_sources),
                         ("Not released yet", report.unreleased),
                         ("Released but not configured (emptied)", report.emptied)):
        lines += ["### " + title, ""]
        # "\<" keeps text such as "got <html>" from being read as an HTML tag.
        lines += ["- " + item.replace("<", "\\<") for item in items] or ["None."]
        lines.append("")
    return "\n".join(lines)


def commit_message(report: UpdateReport) -> str:
    n = len(report.changes)
    if n == 1:
        return "hub: %s\n" % report.changes[0]
    if n == 0:
        return "hub: metadata refresh\n" if report.changed_dirs else "hub: no changes\n"
    return "\n".join(["hub: %d changes" % n, ""] + report.changes) + "\n"


def _write_text(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class ReleaseRefused(Exception):
    pass


def unready_dirs(hub_root: str, dirs: List[HubDir]) -> List[str]:
    """'{dir}: why' for every hub dir without a valid index and a matching md5."""
    out = []  # type: List[str]
    for d in dirs:
        path = os.path.join(hub_root, d.name, "addons.xml")
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            out.append("%s: no addons.xml" % d.name)
            continue
        try:
            validate_index(data)
        except InvalidIndex as e:
            out.append("%s: %s" % (d.name, e))
            continue
        try:
            with open(path + ".md5", "r", encoding="ascii", errors="replace") as f:
                digest = f.read().strip()
        except OSError:
            out.append("%s: no addons.xml.md5" % d.name)
            continue
        if digest != md5_hex(data):
            out.append("%s: addons.xml.md5 does not match addons.xml" % d.name)
    return out


def run_release(config: Config, hub_root: str, addon_path: str, version: str,
                output: Optional[str] = None, local_base: Optional[str] = None) -> int:
    """Rewrite the repository addon.xml with this config's hub dirs. Returns the dir count.

    Raises ReleaseRefused, writing nothing, unless every hub dir already has a valid
    index and md5 under hub_root: Kodi refreshes all of a repository's dirs at once,
    so one dir without them would stop every update from repository.vagval."""
    dirs = hub_dirs(config)
    unready = unready_dirs(hub_root, dirs)
    if unready:
        raise ReleaseRefused("; ".join(unready))
    with open(addon_path, "rb") as f:
        current = f.read()
    data = render_repository_addon(current, dirs, config.base_url, version, local_base)
    with open(output or addon_path, "wb") as f:
        f.write(data)
    return len(dirs)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="make_hub.py", description="VagVal Hub tool")
    sub = parser.add_subparsers(dest="command", required=True)
    up = sub.add_parser("update", help="refresh the hub indexes (writes only under --hub)")
    up.add_argument("--sources", required=True, help="hub/sources.json")
    up.add_argument("--hub", required=True, help="hub folder to write indexes into")
    up.add_argument("--repo-root", required=True,
                    help="repository root (for repo/ and matrix/ ids, repository addon)")
    up.add_argument("--summary", help="write the markdown run summary here")
    up.add_argument("--message", help="write the commit message here")
    rel = sub.add_parser("release",
                         help="rewrite repository.vagval's addon.xml with the hub dirs (by hand)")
    rel.add_argument("--sources", required=True, help="hub/sources.json")
    rel.add_argument("--addon", required=True, help="repo/repository.vagval/addon.xml")
    rel.add_argument("--version", required=True, help="new repository addon version")
    rel.add_argument("--base-url",
                     help="local-test variant: replace https://vagval.com/repo.vagval/ with this")
    rel.add_argument("--output", help="write here instead of rewriting --addon in place")
    rel.add_argument("--hub", default="hub",
                     help="hub folder; every hub dir needs a valid index there (run update first)")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.sources)
    except (ConfigError, ValueError, OSError) as e:
        print("make_hub: config error in %s: %s" % (args.sources, e), file=sys.stderr)
        return 2
    if args.command == "release":
        local_base = args.base_url
        if local_base is not None and not local_base.endswith("/"):
            local_base += "/"
        target = args.output or args.addon
        try:
            count = run_release(config, args.hub, args.addon, args.version, args.output,
                                local_base)
        except ReleaseRefused as e:
            print("make_hub: release refused, run update first (every hub dir needs a "
                  "valid index and md5 in %s): %s" % (args.hub, e), file=sys.stderr)
            return 2
        except (OSError, ValueError, ET.ParseError) as e:
            print("make_hub: release failed for %s: %s" % (args.addon, e), file=sys.stderr)
            return 2
        print("make_hub: wrote %s (version %s, %d hub dirs)" % (target, args.version, count))
        return 0
    report = run_update(config, args.hub, args.repo_root, Net())
    summary = render_summary(report)
    if args.summary:
        _write_text(args.summary, summary)
    if args.message:
        _write_text(args.message, commit_message(report))
    print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
