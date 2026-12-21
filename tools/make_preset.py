#!/usr/bin/env python3
"""The preset maker: turns the owner's own Kodi profile into a preset entry of presets/presets.json.

    python tools/make_preset.py --profile "<Kodi home>" --preset vagval-confluence --name "VagVal Confluence" \\
        --kodi 21 [--description "..."] [--layouts plugin.video.umbrella,...] [--write] [--offline] [--repo-root .]
        [--exclude presets/exclude.json]

It reads the profile (never changes it) and prints the preset for review:
- the top-level addons (the ones no other installed addon requires) that the Hub, our own tiers or Kodi's official
  repo serve for that Kodi version, each with its category from presets/categories.json and its name from its
  addon.xml as plain text (vagval.core.reset.plain_addon_name: Kodi's [COLOR], [B], ... removed). Addons served
  nowhere are reported and left out; with --offline Kodi's repo is not read and addons found nowhere else are kept,
  unverified until CI checks Kodi's repo;
  Installed addons another installed addon requires are named as dependencies and left out;
- the skin and its settings, the language (locale.*), subtitle and other Kodi settings from guisettings.xml, and the
  settings of each --layouts addon. Device and remote-access settings never go in, nor the logins the keepmap lists,
  nor settings that hold a local path (/..., ~..., C:\\..., \\\\server..., file://, smb://, nfs://; special:// stays),
  nor settings whose value is a device id (a UUID), nor skin settings the wizard cannot set, nor the settings
  presets/exclude.json lists (presetlib.exclude: an addon's internal "already done" flags and the like).

With --write it merges the preset into presets/presets.json: the same id is replaced in place, keeping the addon
names, replaces and login hints written there (a name written there wins over addon.xml's) and the description, when
--description is not given; its version is bumped when anything else changed; a new id starts at 1.0.0. It never
commits or pushes.

Exit codes: 0 ok; 2 a setting that looks like a login (by its id, or a URL with a user name in it) or like personal
data (a user name, an e-mail address, an account), named, never its value; 3 anything else that went wrong (a bad
option, an unreadable profile, keepmap, categories, exclude or presets file, addons without a category, a --layouts
addon that is not installed).

This is a thin command line over vagval.core, which holds the rules. Python 3.8 or newer.
"""

import argparse
import dataclasses
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from typing import Any, Dict, FrozenSet, List, NoReturn, Optional, Tuple, Union

_TOOLS = os.path.dirname(os.path.abspath(__file__))
_LIB = os.path.join(os.path.dirname(_TOOLS), "matrix", "plugin.program.vagval", "resources", "lib")
for _path in (_TOOLS, _LIB):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from hublib.config import ConfigError, load_config  # noqa: E402
from hublib.feeds import FeedError, Net  # noqa: E402
from presetlib.exclude import ExcludeError, ExcludeList, excluded_settings, read_exclude, without_excluded  # noqa: E402
from presetlib.indexes import available_ids, near_miss, tiers_for_range  # noqa: E402
from presetlib.privacy import (  # noqa: E402
    device_id_settings,
    has_url_login,
    local_path_settings,
    personal_problems,
    url_login_problems,
    without_device_ids,
    without_local_paths,
)
from vagval.core.fs import LocalFS  # noqa: E402
from vagval.core.keepmap import KeepMap, KeepmapError, credential_problems, load_keepmap, without_logins  # noqa: E402
from vagval.core.overlay import extract_overlay  # noqa: E402
from vagval.core.presets import (  # noqa: E402
    Preset,
    PresetAddon,
    PresetError,
    SkinPart,
    dump_presets,
    find_preset,
    parse_presets,
    preset_from_dict,
    preset_to_dict,
)
from vagval.core.reset import AddonInfo, installed_addons  # noqa: E402
from vagval.core.rules import PROTECTED_ADDONS, is_excluded_setting  # noqa: E402
from vagval.core.versions import kodi_range_for_major  # noqa: E402

EXIT_OK = 0
EXIT_CREDENTIALS = 2
EXIT_PROBLEM = 3

KODI_MAJORS = (20, 21, 22)
FIRST_VERSION = "1.0.0"
DEFAULT_SKIN = "skin.estuary"
DEFAULT_LANGUAGE = "resource.language.en_gb"

# Never a preset addon: the wizard and what it brings (repository.vagval, script.module.certifi); and the kinds of
# addon a preset carries as its own parts (skin, language) or that Kodi pulls in itself (repositories).
_NEVER = frozenset(a.lower() for a in PROTECTED_ADDONS)
_NOT_ADDON_PARTS = ("skin.", "resource.language.", "repository.")
_SKIN_KEY = "lookandfeel.skin"
_LANGUAGE_KEY = "locale.language"
_SUBTITLE_LANGUAGE = "locale.subtitlelanguage"
# A skin setting id the wizard can set (it ends up inside a Skin.* builtin): vagval.core.presets' own rule.
_SKIN_SETTING_ID = re.compile(r"[A-Za-z0-9_.\-]+")
# How Kodi's own settings (guisettings.xml) are named in the maker's messages: "guisettings:<setting id>".
_KODI_SETTINGS = "guisettings"

SettingValue = Union[str, bool]


class _UsageError(Exception):
    pass


class _Problem(Exception):
    """Something that stops the maker with EXIT_PROBLEM; the message is printed as it is."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse would exit with 2, which here means "logins found"; a usage error is a plain problem.
        raise _UsageError(message)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="make_preset.py", description="Turn a Kodi profile into a preset of presets/presets.json.")
    p.add_argument("--profile", required=True, help="the owner's Kodi profile folder (Kodi's home)")
    p.add_argument("--preset", required=True, metavar="ID", help="preset id, e.g. vagval-confluence")
    p.add_argument("--name", required=True, help="display name")
    p.add_argument("--kodi", required=True, type=int, choices=KODI_MAJORS, help="Kodi major release it is for")
    p.add_argument("--description", help="short description (default: the one presets.json already has, or none)")
    p.add_argument("--layouts", default="", metavar="IDS",
                   help="comma-separated addon ids whose settings the preset carries")
    p.add_argument("--write", action="store_true", help="merge the preset into the presets file")
    p.add_argument("--offline", action="store_true", help="do not read Kodi's official index")
    p.add_argument("--repo-root", default=".", help="the repo.vagval checkout (default: %(default)s)")
    p.add_argument("--presets", help="presets file (default: <repo root>/presets/presets.json)")
    p.add_argument("--categories", help="categories file (default: <repo root>/presets/categories.json)")
    p.add_argument("--keepmap", help="keepmap file (default: <repo root>/builds/keepmap.json)")
    p.add_argument("--exclude", help="settings no preset carries (default: <repo root>/presets/exclude.json; "
                                     "a missing file lists none)")
    p.add_argument("--sources", help="Hub sources file (default: <repo root>/hub/sources.json)")
    return p


# ---- reading the profile ---------------------------------------------------------------------------


def _split_addons(installed: Dict[str, AddonInfo], builtin: FrozenSet[str]) -> Tuple[List[str], List[str]]:
    """(top-level addons, dependencies), both as addon.xml spells the ids, sorted. Candidates are the installed
    addons except skins, language resources, repositories, the wizard and its own addons, binary and unreadable
    addons, and the ids Kodi bundles (builtin); a candidate any installed addon requires (optional imports included)
    is a dependency, the others are top-level."""
    required = {req.lower() for info in installed.values() for req in info.requires}
    bundled = {b.lower() for b in builtin}
    top = []  # type: List[str]
    dependencies = []  # type: List[str]
    for key, info in installed.items():
        if key in _NEVER or key in bundled or key.startswith(_NOT_ADDON_PARTS) or not info.readable or info.binary:
            continue
        (dependencies if key in required else top).append(info.addon_id)
    return sorted(top), sorted(dependencies)


def top_level_addons(installed: Dict[str, AddonInfo], builtin: FrozenSet[str]) -> List[str]:
    """The installed addons no installed addon requires, as addon.xml spells their ids, sorted; without skins,
    language resources, repositories, the wizard and its own addons, binary and unreadable addons, and the ids Kodi
    bundles (builtin)."""
    return _split_addons(installed, builtin)[0]


def _settings(data: bytes) -> List[ET.Element]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError("not valid XML: %s" % exc)
    if root.tag != "settings":
        raise ValueError("root element is <%s>, not <settings>" % root.tag)
    return [s for s in root.findall("setting") if s.get("id")]


def read_skin_settings(data: bytes) -> Dict[str, SettingValue]:
    """A skin's settings.xml as preset values: type="bool" settings as true/false, every other one as its text."""
    values = {}  # type: Dict[str, SettingValue]
    for setting in _settings(data):
        text = setting.text or ""
        values[setting.get("id", "")] = text.strip().lower() == "true" if setting.get("type") == "bool" else text
    return values


def read_addon_settings(data: bytes) -> Dict[str, str]:
    """An addon's settings.xml: in the v2 format (Kodi 18+) the settings not marked default="true", in the old
    value= format every setting."""
    values = {}  # type: Dict[str, str]
    for setting in _settings(data):
        if "value" in setting.attrib:
            values[setting.get("id", "")] = setting.get("value", "")
        elif setting.get("default") != "true":
            values[setting.get("id", "")] = setting.text or ""
    return values


def _changed_guisettings(data: bytes) -> Dict[str, str]:
    """Every non-default setting of guisettings.xml, device and remote-access ones included."""
    return {s.get("id", ""): s.text or "" for s in _settings(data) if s.get("default") != "true"}


def split_guisettings(data: bytes) -> Tuple[str, Dict[str, str], Dict[str, str], Dict[str, str]]:
    """(skin id, language, subtitles, kodi_settings) from guisettings.xml; device and remote-access settings
    (rules.is_excluded_setting) are left out of all of them. Raises ValueError for unusable XML.

    language: the non-default locale.* settings except locale.subtitlelanguage, with the current locale.language
    whenever any of them is there; subtitles: the non-default subtitles.* and locale.subtitlelanguage; kodi_settings:
    the overlay (extract_overlay) without those and lookandfeel.skin.
    """
    settings = _settings(data)
    current = {s.get("id", ""): s.text or "" for s in settings}
    changed = {k: v for k, v in _changed_guisettings(data).items() if not is_excluded_setting(k)}
    skin = current.get(_SKIN_KEY, "").strip() or DEFAULT_SKIN

    locale = {k: v for k, v in changed.items() if k.startswith("locale.") and k != _SUBTITLE_LANGUAGE}
    language = {}  # type: Dict[str, str]
    if locale:
        language[_LANGUAGE_KEY] = current.get(_LANGUAGE_KEY, "").strip() or DEFAULT_LANGUAGE
        language.update((k, v) for k, v in locale.items() if k != _LANGUAGE_KEY)
    subtitles = {k: v for k, v in changed.items() if k.startswith("subtitles.") or k == _SUBTITLE_LANGUAGE}
    kodi_settings = {
        k: v for k, v in extract_overlay(data).items()
        if not k.startswith(("locale.", "subtitles.")) and k != _SKIN_KEY
    }  # fmt: skip
    return skin, language, subtitles, kodi_settings


# ---- the presets file ------------------------------------------------------------------------------


def bump_version(version: str) -> str:
    """The version with its last number one higher: "1.0.3" -> "1.0.4"."""
    parts = version.split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    return ".".join(parts)


def _carry_over(old: Preset, new: Preset, keep_description: bool) -> Preset:
    """new with what the owner wrote by hand in old: the name, replaces and login hint of every addon still in the
    preset (ids compared ignoring case), and old's description when keep_description. old's name wins (new's comes
    from addon.xml and only fills an empty one); for replaces and the login hint a value new has itself wins."""
    by_id = {a.id.lower(): a for a in old.addons}
    addons = []  # type: List[PresetAddon]
    for addon in new.addons:
        was = by_id.get(addon.id.lower())
        if was is not None:
            addon = dataclasses.replace(
                addon, name=was.name or addon.name, login_hint=addon.login_hint or was.login_hint,
                replaces=addon.replaces or tuple(r for r in was.replaces if r != addon.id),
            )
        addons.append(addon)
    return dataclasses.replace(new, addons=tuple(addons),
                               description=old.description if keep_description else new.description)


def merge_into(doc: Optional[bytes], preset: Preset, keep_description: bool = False) -> Tuple[bytes, str, bool]:
    """(new document, version written, changed): the presets file doc (None when there is none yet) with preset in
    it. A preset with the same id is replaced in place, keeping the addon names, replaces and login hints written in
    the old entry (and its description, when keep_description); its version goes up only when anything other than
    the version and those kept fields differs (otherwise doc comes back unchanged). A new id is added at the end with
    version 1.0.0. preset's own version is ignored. Raises PresetError when doc is not a presets file or holds an
    invalid preset, so a file that needs fixing by hand is never overwritten."""
    presets = []  # type: List[Preset]
    if doc is not None:
        presets, problems = parse_presets(doc)
        if problems:
            raise PresetError("it has invalid content, refusing to overwrite it: " + "; ".join(problems))
    for index, old in enumerate(presets):
        if old.id != preset.id:
            continue
        merged = _carry_over(old, preset, keep_description)
        if dataclasses.replace(merged, version=old.version) == old:
            return doc or b"", old.version, False
        presets[index] = dataclasses.replace(merged, version=bump_version(old.version))
        return dump_presets(presets), presets[index].version, True
    presets.append(dataclasses.replace(preset, version=FIRST_VERSION))
    return dump_presets(presets), FIRST_VERSION, True


def _write_atomically(path: str, data: bytes) -> None:
    """Replace the file in one step, so an interrupted run never leaves half a file."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    part = path + ".part"
    try:
        with open(part, "wb") as fh:
            fh.write(data)
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)


# ---- helpers ---------------------------------------------------------------------------------------


def _read(path: str, what: str) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as exc:
        raise _Problem("cannot read %s %s: %s" % (what, path, exc))


def _read_categories(path: str) -> Tuple[List[str], Dict[str, str]]:
    """(category ids in order, addon id -> category) from categories.json."""
    try:
        doc = json.loads(_read(path, "the categories file").decode("utf-8"))
    except ValueError as exc:
        raise _Problem("cannot use the categories file %s: %s" % (path, exc))
    order = doc.get("categories") if isinstance(doc, dict) else None
    addons = doc.get("addons") if isinstance(doc, dict) else None
    if (not isinstance(doc, dict) or isinstance(doc.get("schema"), bool) or doc.get("schema") != 1
            or not isinstance(order, list) or not all(isinstance(c, str) for c in order)
            or not isinstance(addons, dict) or not all(isinstance(c, str) and c in order for c in addons.values())):
        raise _Problem("cannot use the categories file %s: it needs schema 1, a categories list and an addons map "
                       "whose categories are in that list" % path)
    return order, dict(addons)


def _layout_ids(text: str) -> List[str]:
    return list(dict.fromkeys(i.strip() for i in text.split(",") if i.strip()))


def _count(n: int, what: str) -> str:
    return "%d %s%s" % (n, what, "" if n == 1 else "s")


@dataclasses.dataclass
class _LeftOut:
    """What settings lose on their way into a public preset ("addon:setting" entries, no values)."""

    logins: List[str] = dataclasses.field(default_factory=list)  # refused
    personal: List[str] = dataclasses.field(default_factory=list)  # refused
    local_paths: List[str] = dataclasses.field(default_factory=list)  # dropped
    device_ids: List[str] = dataclasses.field(default_factory=list)  # dropped
    excluded: List[str] = dataclasses.field(default_factory=list)  # dropped: presets/exclude.json lists them
    login_count: int = 0  # dropped as logins: the keepmap's ids and blank login-like ones


def _public_values(addon_id: str, values: Dict[str, SettingValue], km: KeepMap, exclude: ExcludeList,
                   left: _LeftOut) -> Dict[str, SettingValue]:
    """The values a public preset may carry. The settings the exclude list names and the ids the keepmap lists for
    the addon are left out; anything else that holds a login, by its id or as a URL with a user name in it, is refused
    (left.logins); then settings holding a local path or a device id are left out and the rest that look personal are
    refused (left.personal)."""
    left.excluded.extend(excluded_settings(exclude, addon_id, values))
    values = without_excluded(exclude, addon_id, values)
    entry = km.get(addon_id)
    listed = set(entry.settings) if entry is not None else set()
    rest = {k: v for k, v in values.items() if k not in listed}
    left.logins.extend(sorted(set(credential_problems(addon_id, rest, km)) | set(url_login_problems(addon_id, rest))))
    kept = without_logins(addon_id, rest, km)
    left.login_count += len(values) - len(kept)
    kept = {k: v for k, v in kept.items() if not has_url_login(v)}  # refused above; named once, not as a path too
    left.local_paths.extend(local_path_settings(addon_id, kept))
    kept = without_local_paths(kept)
    left.device_ids.extend(device_id_settings(addon_id, kept))
    kept = without_device_ids(kept)
    left.personal.extend(personal_problems(addon_id, kept))
    return kept


def _fail(*lines: str) -> int:
    for line in lines:
        print(line)
    return EXIT_PROBLEM


# ---- main ------------------------------------------------------------------------------------------


def main(argv: Optional[List[str]] = None, net: Optional[Any] = None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError as exc:
        return _fail(parser.format_usage().rstrip(), "make_preset.py: error: %s" % exc)
    try:
        return _make(args, net)
    except _Problem as exc:
        return _fail(str(exc))


def _make(args: argparse.Namespace, net: Optional[Any]) -> int:
    root = args.repo_root
    presets_path = args.presets or os.path.join(root, "presets", "presets.json")
    categories_path = args.categories or os.path.join(root, "presets", "categories.json")
    keepmap_path = args.keepmap or os.path.join(root, "builds", "keepmap.json")
    exclude_path = args.exclude or os.path.join(root, "presets", "exclude.json")
    sources_path = args.sources or os.path.join(root, "hub", "sources.json")
    kodi_min, kodi_max = kodi_range_for_major(args.kodi)
    try:  # the options a preset needs, checked by the catalog's own rules before anything is read
        preset_from_dict({"id": args.preset, "name": args.name, "description": args.description or "",
                          "version": FIRST_VERSION, "kodi": {"min": kodi_min, "max": kodi_max}})
    except PresetError as exc:
        raise _Problem("the options do not make a valid preset: %s" % exc)

    try:
        config = load_config(sources_path)
    except (OSError, ValueError, ConfigError) as exc:
        raise _Problem("cannot use the Hub sources file %s: %s" % (sources_path, exc))
    try:
        km = load_keepmap(_read(keepmap_path, "the keepmap"))
    except KeepmapError as exc:
        raise _Problem("cannot use the keepmap %s: %s" % (keepmap_path, exc))
    order, category_of = _read_categories(categories_path)
    try:
        exclude = read_exclude(exclude_path)
    except ExcludeError as exc:
        raise _Problem("cannot use the exclude file %s: %s" % (exclude_path, exc))
    tiers = tiers_for_range(config, kodi_min, kodi_max)
    if len(tiers) != 1:
        raise _Problem("Kodi %d (%s to %s) needs exactly one tier in %s, found %d: %s"
                       % (args.kodi, kodi_min, kodi_max, sources_path, len(tiers),
                          ", ".join(t.name for t in tiers) or "none"))
    tier = tiers[0]

    # The profile.
    if not os.path.isdir(args.profile):
        raise _Problem("--profile %s is not a folder" % args.profile)
    userdata = os.path.join(args.profile, "userdata")
    gui_path = os.path.join(userdata, "guisettings.xml")
    try:
        gui = _read(gui_path, "Kodi's settings")
        skin_id, language, subtitles, kodi_settings = split_guisettings(gui)
        device_count = sum(1 for k in _changed_guisettings(gui) if is_excluded_setting(k))
    except ValueError as exc:
        raise _Problem("cannot use %s: %s" % (gui_path, exc))
    installed = installed_addons(LocalFS(), args.profile)
    layout_ids = []  # type: List[str]
    for wanted in _layout_ids(args.layouts):
        info = installed.get(wanted.lower())
        if info is None:
            raise _Problem("--layouts %s is not installed in %s" % (wanted, args.profile))
        layout_ids.append(info.addon_id)

    # The addons the tier serves.
    if net is None and not args.offline:
        net = Net()
    try:
        available = available_ids(root, config, tier, net, offline=args.offline)
    except (OSError, FeedError) as exc:
        raise _Problem("cannot read the addon indexes for Kodi tier %s: %s" % (tier.name, exc))
    top, dependencies = _split_addons(installed, config.builtin)
    if dependencies:
        print("Left out as dependencies: %s" % ", ".join(dependencies))
    unknown = [i for i in top if i not in available.sources]
    if unknown and args.offline:
        print("Kept, unverified until CI checks Kodi's repo for Kodi %d: %s" % (args.kodi, ", ".join(unknown)))
    elif unknown:
        print("Not served by the Hub, our tiers or Kodi's repo for Kodi %d: %s" % (args.kodi, ", ".join(unknown)))
    for addon_id in unknown:
        hint = near_miss(available, addon_id)
        if hint:
            print("%s: did you mean %s?" % (addon_id, hint))
    kept = top if args.offline else [i for i in top if i in available.sources]

    uncategorised = [i for i in kept if i not in category_of]
    if uncategorised:
        return _fail("No category for: %s \u2014 add them to %s" % (", ".join(uncategorised), categories_path))
    kept.sort(key=lambda i: (order.index(category_of[i]), i))

    # Kodi, skin and layout settings, without logins, local paths or personal data.
    left = _LeftOut()
    language, subtitles, kodi_settings = (  # type: ignore  # text values in, text values out
        _public_values(_KODI_SETTINGS, part, km, exclude, left) for part in (language, subtitles, kodi_settings))
    skin_path = os.path.join(userdata, "addon_data", skin_id, "settings.xml")
    try:
        skin_values = read_skin_settings(_read(skin_path, "the skin settings")) if os.path.exists(skin_path) else {}
    except ValueError as exc:
        raise _Problem("cannot use %s: %s" % (skin_path, exc))
    unsettable = [k for k in skin_values if not _SKIN_SETTING_ID.fullmatch(k)]
    if unsettable:
        print("Skipped skin settings the wizard can't set: %s" % ", ".join(unsettable))
    skin_values = {k: v for k, v in skin_values.items() if k not in unsettable}
    skin_settings = _public_values(skin_id, skin_values, km, exclude, left)
    layouts = {}  # type: Dict[str, Dict[str, str]]
    for addon_id in layout_ids:
        path = os.path.join(userdata, "addon_data", addon_id, "settings.xml")
        try:
            values = read_addon_settings(_read(path, "the settings of %s" % addon_id))
        except ValueError as exc:
            raise _Problem("cannot use %s: %s" % (path, exc))
        layout = _public_values(addon_id, dict(values), km, exclude, left)
        layouts[addon_id] = dict(layout)  # type: ignore  # read_addon_settings gives text values only
    for label, entries in (("Left out by %s" % (args.exclude or "presets/exclude.json"), left.excluded),
                           ("Dropped settings holding a local path", left.local_paths),
                           ("Dropped settings holding a device id", left.device_ids),
                           ("Settings that look like logins", left.logins),
                           ("Settings that look personal", left.personal)):
        if entries:
            print("%s: %s" % (label, ", ".join(sorted(set(entries)))))
    if left.logins or left.personal:
        print("A public preset must not carry logins or personal data: clear them in the profile, or add them to "
              "the keepmap (%s), then run again." % keepmap_path)
        return EXIT_CREDENTIALS

    preset = Preset(
        id=args.preset, name=args.name, description=args.description or "", version=FIRST_VERSION,
        kodi_min=kodi_min, kodi_max=kodi_max,
        addons=tuple(PresetAddon(i, category_of[i], name=installed[i.lower()].name) for i in kept),
        skin=SkinPart(skin_id, skin_settings), language=language, subtitles=subtitles,
        kodi_settings=kodi_settings, addon_layouts=layouts,
    )
    try:
        preset = preset_from_dict(preset_to_dict(preset))  # the catalog's own rules, as the wizard will read it
    except PresetError as exc:
        raise _Problem("the profile does not make a valid preset: %s" % exc)
    existing = _read(presets_path, "the presets file") if os.path.exists(presets_path) else None
    try:  # also on a dry run, so the preset printed is the one --write writes (version, kept hand-written fields)
        document, version, changed = merge_into(existing, preset, keep_description=args.description is None)
        merged = find_preset(parse_presets(document)[0], preset.id)
    except PresetError as exc:
        raise _Problem("cannot use the presets file %s: %s" % (presets_path, exc))
    assert merged is not None  # merge_into has just put it there
    preset = merged

    print("--- preset ---")
    print(json.dumps(preset_to_dict(preset), indent=2, ensure_ascii=False))
    print("--- end ---")
    print("Left out: %s, %s, %s, %s" % (_count(left.login_count, "login setting"),
                                        _count(len(left.local_paths), "local-path setting"),
                                        _count(len(left.device_ids), "device-id setting"),
                                        _count(device_count, "device or remote-access setting")))
    if args.write:
        if changed:
            _write_atomically(presets_path, document)
            print("Wrote %s v%s to %s" % (preset.id, version, presets_path))
        else:
            print("No changes; %s stays v%s" % (preset.id, version))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
