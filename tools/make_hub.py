#!/usr/bin/env python3
"""VagVal Hub: write hub/<dir>/addons.xml indexes that link other developers' addons.

    python tools/make_hub.py update --sources hub/sources.json --hub hub --repo-root .
    python tools/make_hub.py release --sources hub/sources.json \\
        --addon repo/repository.vagval/addon.xml --version 1.5 [--base-url URL] [--output PATH]

`update` writes only under the hub folder. A source that misbehaves keeps its last
good index; problems and failing sources are reported, not fatal (exit 0). A config
error or an unreadable official Kodi index exits 2, the latter before anything is
written.

`release` is run by hand: it rewrites repository.vagval's addon.xml with one hub
<dir> per hub dir and the given version (in place, or to --output). --base-url
writes a local-test variant whose vagval.com URLs point at that server instead.
Afterwards run _repo_generator.py and review the diff.
"""
import argparse
import os
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hublib.config import Config, ConfigError, HubDir, Source, hub_dirs, load_config  # noqa: E402
from hublib.feeds import (AddonEntry, FeedError, Net, addon_xml_from_zip,  # noqa: E402
                          newest_zip, parse_addon_xml, parse_index)
from hublib.index import (InvalidIndex, read_index, render_index,  # noqa: E402
                          validate_index, write_index)
from hublib.repoaddon import render_repository_addon  # noqa: E402
from hublib.resolve import resolve_tier  # noqa: E402

Entries = Dict[str, AddonEntry]

OWN_INDEXES = (("repo", "zips", "addons.xml"), ("matrix", "zips", "addons.xml"))
REPOSITORY_ADDON = ("repo", "repository.vagval", "addon.xml")


@dataclass
class UpdateReport:
    changes: List[str] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    failed_sources: List[str] = field(default_factory=list)
    unreleased: List[str] = field(default_factory=list)
    changed_dirs: List[str] = field(default_factory=list)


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
    data = net.fetch(datadir.rstrip("/") + "/" + filename)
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
            entries = parse_index(net.fetch(sdir.info))
        else:
            entries = _folder_entries(source, sdir.datadir,
                                      [last[d.name] for d in mine], net)
        for d in targets:
            feeds[d.name] = entries
    return feeds


def _check_zips(d: HubDir, entries: List[AddonEntry], last: Entries,
                status: Callable[[str], str], problems: List[str],
                dropped: Set[str]) -> List[AddonEntry]:
    """Keep entries whose zip answers. An inconclusive check never drops or downgrades:
    it keeps the last good entry, or the new one when there is none. A missing zip
    falls back to the last good entry while that zip still answers, else drops."""
    kept = []  # type: List[AddonEntry]
    for entry in entries:
        url = _zip_url(d.datadir, entry)
        state = status(url)
        if state == "ok":
            kept.append(entry)
            continue
        old = last.get(entry.addon_id)
        if state == "unknown":
            keep = old if old is not None else entry
            kept.append(keep)
            problems.append("%s %s: zip check inconclusive, kept %s"
                            % (entry.addon_id, entry.version, keep.version))
            continue
        old_state = "missing"
        if old is not None and _zip_url(d.datadir, old) != url:
            old_state = status(_zip_url(d.datadir, old))
        if old is not None and old_state != "missing":
            kept.append(old)
            problems.append("%s %s: zip missing, kept %s%s"
                            % (entry.addon_id, entry.version, old.version,
                               "" if old_state == "ok" else " (its zip check inconclusive)"))
        else:
            dropped.add(entry.addon_id)
            problems.append("%s: zip missing, dropped" % entry.addon_id)
    return kept


def _check_tier(tier_dirs: List[HubDir], placed: Dict[str, List[AddonEntry]],
                last: Dict[str, Entries], status: Callable[[str], str],
                problems: List[str]) -> Dict[str, List[AddonEntry]]:
    """Zip-check one tier's dirs, then drop whatever needs a dropped id, until stable."""
    dropped = set()  # type: Set[str]
    kept = {d.name: _check_zips(d, placed.get(d.name, []), last[d.name], status,
                                problems, dropped)
            for d in tier_dirs}
    changed = bool(dropped)
    while changed:
        changed = False
        for d in tier_dirs:
            for entry in list(kept[d.name]):
                need = [r.addon_id for r in entry.requires
                        if not r.optional and r.addon_id in dropped]
                if need:
                    kept[d.name].remove(entry)
                    dropped.add(entry.addon_id)
                    problems.append("%s: dropped (needs %s, whose zip is missing)"
                                    % (entry.addon_id, need[0]))
                    changed = True
    return kept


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


def _unreleased(dirs: List[HubDir], repo_root: str, hub_base_url: str,
                problems: List[str]) -> List[str]:
    path = os.path.join(repo_root, *REPOSITORY_ADDON)
    released = set()  # type: Set[str]
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                released = released_dirs(f.read(), hub_base_url)
        except ET.ParseError as e:
            problems.append("repository addon unreadable: %s" % e)
    return [d.name for d in dirs if d.name not in released]


def run_update(config: Config, hub_root: str, repo_root: str, net) -> UpdateReport:
    official = _official(config, net)  # SystemExit(2) before anything is written
    own = own_ids(repo_root)
    dirs = hub_dirs(config)
    report = UpdateReport()
    problems = []  # type: List[str]

    # Last good index per hub dir: None = no file yet; unreadable files count as {}.
    last_good = {}  # type: Dict[str, Optional[Entries]]
    for d in dirs:
        try:
            last_good[d.name] = read_index(hub_root, d.name)
        except FeedError as e:
            problems.append("%s: last index unreadable (%s)" % (d.name, e))
            last_good[d.name] = {}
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

    checked = {}  # type: Dict[str, str]

    def url_status(url: str) -> str:
        if url not in checked:
            checked[url] = net.url_status(url)
        return checked[url]

    final = {}  # type: Dict[str, List[AddonEntry]]
    for tier in config.tiers:
        final.update(_check_tier([d for d in dirs if d.tier == tier.name
                                  and d.source not in failed],
                                 placed, last, url_status, problems))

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
            # Never replace an existing index because of a failure, but make sure every
            # hub dir has one: a missing index would fail Kodi's whole-repository refresh.
            rendered = [(d, [], render_index([])) for d in mine
                        if last_good[d.name] is None]
        for d, entries, data in rendered:
            if write_index(hub_root, d.name, data):
                report.changed_dirs.append(d.name)
            changes |= _changes(last[d.name], entries)

    report.changes = sorted(changes)
    report.failed_sources = failed
    report.unreleased = _unreleased(dirs, repo_root, config.base_url, problems)
    report.problems = list(dict.fromkeys(problems))
    return report


def render_summary(report: UpdateReport) -> str:
    lines = ["## VagVal Hub update", ""]
    for title, items in (("Updated", report.changes),
                         ("Problems", report.problems),
                         ("Failing sources", report.failed_sources),
                         ("Not released yet", report.unreleased)):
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


def run_release(config: Config, addon_path: str, version: str,
                output: Optional[str] = None, local_base: Optional[str] = None) -> int:
    """Rewrite the repository addon.xml with this config's hub dirs. Returns the dir count."""
    with open(addon_path, "rb") as f:
        current = f.read()
    dirs = hub_dirs(config)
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
            count = run_release(config, args.addon, args.version, args.output, local_base)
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
