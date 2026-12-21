#!/usr/bin/env python3
"""The check that the published presets are sound (spec §6.5). CI runs it on every push and every week.

    python tools/check_presets.py [--repo-root .] [--presets F] [--categories F] [--keepmap F] [--sources F]
        [--exclude F] [--offline]

It reads presets/presets.json and presets/categories.json and fails (exit 1, one problem per line) when:
- presets.json does not parse, or a preset breaks the catalog's rules (this includes device and remote-access
  settings, which are reported there, once);
- categories.json is not schema 1, has duplicate or malformed category ids, or maps an addon to an unknown category,
  or a preset addon's category is not listed;
- an addon, the skin, the language resource or a layout addon is not served for a Kodi tier the preset covers (the
  Hub's indexes, our own two indexes, what Kodi bundles, or Kodi's official repository for that tier), with a hint
  when only the case differs. Not being able to read Kodi's official index is a failure too;
- a preset addon replaces one of the wizard's protected addons;
- a skin setting, a layout setting or a language/subtitles/Kodi setting holds a login (a listed or login-looking id,
  or a URL with a user name in it), a local path, a device id (a UUID) or personal data, or is one presets/exclude.json
  lists (a malformed exclude file fails too; a missing one lists none). Problems name "addon:setting", never a value.

With --offline Kodi's official index is not read (and no network is made): ids found nowhere else are printed as
"warning: ... unverified" and do not fail the check. Exit 0 prints "OK: <n> presets".

Python 3.8 or newer.
"""

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_LIB = os.path.join(os.path.dirname(_TOOLS), "matrix", "plugin.program.vagval", "resources", "lib")
for _path in (_TOOLS, _LIB):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from hublib.config import ConfigError, load_config  # noqa: E402
from hublib.feeds import FeedError, Net  # noqa: E402
from presetlib.exclude import ExcludeError, ExcludeList, excluded_settings, read_exclude  # noqa: E402
from presetlib.indexes import Available, available_ids, near_miss, tiers_for_range  # noqa: E402
from presetlib.privacy import (  # noqa: E402
    device_id_settings,
    has_url_login,
    local_path_settings,
    personal_problems,
    url_login_problems,
)
from vagval.core.keepmap import KeepMap, KeepmapError, credential_problems, load_keepmap  # noqa: E402
from vagval.core.presets import Preset, PresetError, language_resource, parse_presets  # noqa: E402
from vagval.core.rules import PROTECTED_ADDONS  # noqa: E402

_CATEGORY_ID = re.compile(r"[a-z0-9_-]{1,32}")
_KODI_SETTINGS = "guisettings"  # the pseudo addon id make_preset.py gives language/subtitles/Kodi settings


class _Fatal(Exception):
    pass


def _read(path: str, what: str) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as exc:
        raise _Fatal("cannot read %s %s: %s" % (what, path, exc))


def _categories(path: str, problems: List[str]) -> List[str]:
    """The category ids of categories.json (problems gets everything wrong with the file)."""
    try:
        doc = json.loads(_read(path, "the categories file").decode("utf-8-sig"))
    except ValueError as exc:
        raise _Fatal("categories.json is not valid JSON: %s" % exc)
    if not isinstance(doc, dict) or isinstance(doc.get("schema"), bool) or doc.get("schema") != 1:
        raise _Fatal("categories.json: schema must be 1")
    order = doc.get("categories")
    if not isinstance(order, list) or not order or not all(isinstance(c, str) for c in order):
        raise _Fatal("categories.json: categories must be a non-empty list of ids")
    seen = set()
    for cat in order:
        if not _CATEGORY_ID.fullmatch(cat):
            problems.append("categories.json: category id %r is not [a-z0-9_-]{1,32}" % cat)
        elif cat in seen:
            problems.append("categories.json: duplicate category %s" % cat)
        seen.add(cat)
    addons = doc.get("addons")
    if not isinstance(addons, dict):
        raise _Fatal("categories.json: addons must be an object")
    for addon_id, cat in sorted(addons.items()):
        if not isinstance(cat, str) or cat not in seen:
            problems.append("categories.json: %s is in category %s, which is not listed" % (addon_id, cat))
    return list(order)


def _setting_problems(label: str, addon_id: str, values: Dict[str, Any], km: KeepMap,
                      exclude: ExcludeList) -> List[str]:
    """What is wrong with one settings map of a published preset: logins, local paths, device ids, personal data,
    excluded settings (ids only)."""
    logins = sorted(set(credential_problems(addon_id, values, km)) | set(url_login_problems(addon_id, values)))
    plain = {k: v for k, v in values.items() if not has_url_login(v)}  # named as logins; not again as paths
    out = ["%s: login setting %s" % (label, p) for p in logins]
    out += ["%s: local path in %s" % (label, p) for p in local_path_settings(addon_id, plain)]
    out += ["%s: device id in %s" % (label, p) for p in device_id_settings(addon_id, plain)]
    out += ["%s: personal setting %s" % (label, p) for p in personal_problems(addon_id, plain)]
    out += ["%s: excluded setting %s" % (label, p) for p in excluded_settings(exclude, addon_id, values)]
    return out


def _privacy(preset: Preset, km: KeepMap, exclude: ExcludeList) -> List[str]:
    out = []  # type: List[str]
    if preset.skin is not None:
        out += _setting_problems(preset.id, preset.skin.id, dict(preset.skin.settings), km, exclude)
    for addon_id, values in sorted(preset.addon_layouts.items()):
        out += _setting_problems(preset.id, addon_id, dict(values), km, exclude)
    for part in (preset.language, preset.subtitles, preset.kodi_settings):
        out += _setting_problems(preset.id, _KODI_SETTINGS, dict(part), km, exclude)
    return list(dict.fromkeys(out))


def _ids(preset: Preset) -> List[str]:
    ids = [a.id for a in preset.addons]
    if preset.skin is not None:
        ids.append(preset.skin.id)
    if language_resource(preset):
        ids.append(language_resource(preset))
    ids += sorted(preset.addon_layouts)
    return list(dict.fromkeys(ids))


def _check_preset(preset: Preset, order: List[str], km: KeepMap, protected: Tuple[str, ...],
                  exclude: ExcludeList) -> List[str]:
    out = []  # type: List[str]
    for addon in preset.addons:
        if addon.category not in order:
            out.append("%s: %s has category %s, which categories.json does not list" % (preset.id, addon.id,
                                                                                         addon.category))
        for replaced in addon.replaces:
            if replaced.lower() in protected:
                out.append("%s: %s replaces a protected addon %s" % (preset.id, addon.id, replaced.lower()))
    return out + _privacy(preset, km, exclude)


def _served(args: argparse.Namespace, presets: List[Preset], net: Optional[Any],
            problems: List[str], warnings: List[str]) -> None:
    try:
        config = load_config(args.sources or os.path.join(args.repo_root, "hub", "sources.json"))
    except (OSError, ValueError, ConfigError) as exc:
        raise _Fatal("cannot use the Hub sources file: %s" % exc)
    if net is None and not args.offline:
        net = Net()
    cache = {}  # type: Dict[str, Optional[Available]]
    for preset in presets:
        tiers = tiers_for_range(config, preset.kodi_min, preset.kodi_max)
        if not tiers:
            problems.append("%s: no Kodi tier covers %s to %s" % (preset.id, preset.kodi_min, preset.kodi_max))
        for tier in tiers:
            if tier.name not in cache:
                try:
                    cache[tier.name] = available_ids(args.repo_root, config, tier, net, offline=args.offline)
                except FeedError as exc:
                    problems.append("cannot read Kodi's official index for %s: %s" % (tier.name, exc))
                    cache[tier.name] = None
            available = cache[tier.name]
            if available is None:
                continue
            for addon_id in _ids(preset):
                if addon_id in available.sources:
                    continue
                hint = near_miss(available, addon_id)
                if hint:
                    problems.append("%s: %s isn't served for Kodi tier %s (did you mean %s?)"
                                    % (preset.id, addon_id, tier.name, hint))
                elif available.official_checked:
                    problems.append("%s: %s isn't served for Kodi tier %s" % (preset.id, addon_id, tier.name))
                else:
                    warnings.append("warning: %s: %s is unverified for Kodi tier %s (Kodi's official index was not "
                                    "read)" % (preset.id, addon_id, tier.name))


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="check_presets.py", description="Check the published presets.")
    p.add_argument("--repo-root", default=".", help="the repo.vagval checkout (default: %(default)s)")
    p.add_argument("--presets", help="presets file (default: <repo root>/presets/presets.json)")
    p.add_argument("--categories", help="categories file (default: <repo root>/presets/categories.json)")
    p.add_argument("--keepmap", help="keepmap file (default: <repo root>/builds/keepmap.json)")
    p.add_argument("--sources", help="Hub sources file (default: <repo root>/hub/sources.json)")
    p.add_argument("--exclude", help="settings no preset carries (default: <repo root>/presets/exclude.json; "
                                     "a missing file lists none)")
    p.add_argument("--offline", action="store_true", help="do not read Kodi's official index")
    return p


def _run(args: argparse.Namespace, net: Optional[Any], problems: List[str], warnings: List[str]) -> int:
    root = args.repo_root
    try:
        km = load_keepmap(_read(args.keepmap or os.path.join(root, "builds", "keepmap.json"), "the keepmap"))
    except KeepmapError as exc:
        raise _Fatal("cannot use the keepmap: %s" % exc)
    order = _categories(args.categories or os.path.join(root, "presets", "categories.json"), problems)
    exclude_path = args.exclude or os.path.join(root, "presets", "exclude.json")
    try:
        exclude = read_exclude(exclude_path)
    except ExcludeError as exc:
        raise _Fatal("cannot use the exclude file %s: %s" % (exclude_path, exc))
    data = _read(args.presets or os.path.join(root, "presets", "presets.json"), "the presets file")
    try:
        presets, parse_problems = parse_presets(data)
    except PresetError as exc:
        raise _Fatal("presets.json: %s" % exc)
    problems.extend(parse_problems)
    for preset in presets:
        problems.extend(_check_preset(preset, order, km, PROTECTED_ADDONS, exclude))
    _served(args, presets, net, problems, warnings)
    return len(presets)


def main(argv: Optional[List[str]] = None, net: Optional[Any] = None) -> int:
    args = _parser().parse_args(argv)
    problems = []  # type: List[str]
    warnings = []  # type: List[str]
    count = 0
    try:
        count = _run(args, net, problems, warnings)
    except _Fatal as exc:
        problems.append(str(exc))
    for line in warnings + problems:
        print(line)
    if problems:
        return 1
    print("OK: %d presets" % count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
