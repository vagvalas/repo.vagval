"""Wipe the Kodi home before a restore or a reset, and the smart and FULL reset removals built on it (spec §6.4a).

What the wipe never removes:
- addons/: the protected addons (rules.PROTECTED_ADDONS) and the binary addons installed on this device;
- userdata/: the wizard's data folder, guisettings.xml (the overlay is merged into it), profiles.xml and the
  profiles/ it lists, peripheral_data/ and Kodi's Database/Addons<N>.db (written, never deleted or replaced).

A file that cannot be removed (Windows locks open databases and loaded DLLs) is reported in ApplyReport.locked and
the wipe carries on. The wipe empties a database in userdata/Database/ that cannot be deleted (Kodi keeps MyVideos,
MyMusic, Textures, ... open on Windows, where SQLite shares them for writing): an empty file is an empty database,
which Kodi fills again on its next start. Those are listed in ApplyReport.emptied; only one that cannot be emptied
either is locked.

A smart reset (smart_remove) removes only addons outside a keep set, with their addon_data, and the caches: it keeps
the library, watched history, favourites, sources, every Kodi setting and any addon_data whose addon it does not
remove (a leftover, or an addon Kodi installed outside the home). smart_keep works the keep set out from the
installed addons (installed_addons) and the parts the user left unticked (keep_choice_for), with their dependencies.
A FULL reset (full_remove) is the wipe plus a guisettings.xml cut down to the device's own settings. smart_preview and
full_preview say beforehand which addons each removes; user_facing tells the addons a user knows by name from the
helpers the questions only count, and AddonInfo.name is the name the user reads (plain_addon_name).

Addon ids are compared lower-cased everywhere: Windows, macOS and Android file systems ignore case, and an old
plugin.video.AliveGR is the same addon as plugin.video.alivegr.

Kodi-visible I/O goes through the FS passed in. Pure Python, no Kodi imports.
"""

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from .. import ADDON_ID
from .fs import FS
from .maintenance import clear_cache, clear_thumbnails
from .overlay import device_settings_only
from .presets import ADDON_PREFIX, PART_LANGUAGE, PART_SKIN, Preset
from .rules import PROTECTED_ADDONS, addon_id, is_binary_addon

# A device guisettings.xml that cannot be parsed is kept under this name and replaced by a fresh one.
BROKEN_SUFFIX = ".vagval-broken"

# Names are compared case-insensitively: Windows, macOS and Android file systems ignore case.
_PROTECTED = frozenset(addon.lower() for addon in PROTECTED_ADDONS)
_WIZARD = ADDON_ID.lower()
_KEPT_USERDATA_FILES = ("guisettings.xml", "profiles.xml")
_KEPT_USERDATA_FOLDERS = ("peripheral_data", "profiles")
# Kodi's live addon database and the files SQLite keeps next to it: deleting a journal would corrupt the database.
_ADDONS_DB_FILE = re.compile(r"Addons\d+\.db(-wal|-shm|-journal)?\Z", re.IGNORECASE)
# Any other database in userdata/Database/, and its sidecars: what the wipe empties when it cannot delete it.
_DATABASE_FILE = re.compile(r".+\.db(-wal|-shm|-journal)?\Z", re.IGNORECASE)
# Kodi's download caches inside addons/: a smart reset empties them, they hold no addon.
_ADDON_CACHE_FOLDERS = ("packages", "temp")
_LANGUAGE_RESOURCE = "resource.language."


@dataclass
class ApplyReport:
    locked: List[str]  # paths that could not be removed, and addon folders kept because addon.xml is unusable
    db_written: bool = False  # False when there is no usable Addons DB: first start enables the addons instead
    emptied: List[str] = field(default_factory=list)  # databases the wipe emptied because they could not be deleted
    removed_addons: List[str] = field(default_factory=list)  # addon ids a reset removed


# ---- what stays ------------------------------------------------------------------------------------


def _protected(fs: FS, addon_dir: str, name: str, locked: List[str]) -> bool:
    """True when the addon folder must stay: a protected addon, or a binary addon installed on this device.

    A folder without addon.xml holds no addon, so it is not protected (unless its name is). One whose addon.xml is
    there but cannot be read or parsed may still be a binary addon (its native files are only looked at once the XML
    parses): it stays and is reported.
    """
    if name.lower() in _PROTECTED:
        return True
    xml_path = os.path.join(addon_dir, "addon.xml")
    if not fs.exists(xml_path):
        return False
    try:
        return is_binary_addon(fs.read_bytes(xml_path), fs.walk_files(addon_dir))
    except (OSError, ValueError, LookupError):  # unreadable, unparseable, or an unknown encoding
        locked.append(addon_dir)
        return True


def _clear(fs: FS, folder: str, keep: Callable[[str, bool], bool], locked: List[str]) -> None:
    """Remove every file and folder directly inside folder for which keep(name, is_folder) is False."""
    folders, files = fs.listdir(folder)
    for name in files:
        path = os.path.join(folder, name)
        if not keep(name, False) and not fs.delete(path):
            locked.append(path)
    for name in folders:
        if not keep(name, True):
            locked.extend(fs.rmtree(os.path.join(folder, name)))


def _empty(fs: FS, path: str) -> bool:
    """Truncate a file to zero bytes; True when that worked."""
    try:
        fs.write_bytes(path, b"")
    except OSError:
        return False
    return True


def _clear_databases(fs: FS, folder: str, locked: List[str], emptied: List[str]) -> None:
    """Empty userdata/Database/ except Kodi's Addons DB. A database (or sidecar) that cannot be deleted is emptied."""
    folders, files = fs.listdir(folder)
    for name in files:
        path = os.path.join(folder, name)
        if _ADDONS_DB_FILE.match(name) or fs.delete(path):
            continue
        if _DATABASE_FILE.match(name) and _empty(fs, path):
            emptied.append(path)
        else:
            locked.append(path)
    for name in folders:
        locked.extend(fs.rmtree(os.path.join(folder, name)))


def wipe_home(fs: FS, home: str, locked: List[str], emptied: List[str]) -> None:
    addons = os.path.join(home, "addons")
    _clear(
        fs,
        addons,
        lambda name, is_folder: is_folder and _protected(fs, os.path.join(addons, name), name, locked),
        locked,
    )

    userdata = os.path.join(home, "userdata")
    folders, files = fs.listdir(userdata)
    for name in files:
        path = os.path.join(userdata, name)
        if name.lower() not in _KEPT_USERDATA_FILES and not fs.delete(path):
            locked.append(path)
    for name in folders:
        path, lower = os.path.join(userdata, name), name.lower()
        if lower == "addon_data":
            _clear(fs, path, lambda entry, is_folder: entry.lower() == _WIZARD, locked)
        elif lower == "database":
            _clear_databases(fs, path, locked, emptied)
        elif lower not in _KEPT_USERDATA_FOLDERS:
            locked.extend(fs.rmtree(path))


# ---- the installed addons --------------------------------------------------------------------------


# The Kodi label formatting an addon.xml name may carry: [COLOR ...], [B], [I], [UPPERCASE], [LOWERCASE],
# [CAPITALIZE] and their closing tags. [CR] is a line break.
_NAME_TAG = re.compile(r"\[/?(?:COLOR|B|I|UPPERCASE|LOWERCASE|CAPITALIZE)(?:\s[^\[\]]*)?\]", re.IGNORECASE)
_NAME_BREAK = re.compile(r"\[CR\]", re.IGNORECASE)
# Addons a user knows by name (spec: the questions name only these): every other kind is a helper (a library, a
# scraper, artwork, a repository, a language, a decoder, ...) and is only counted.
_USER_FACING = ("plugin.", "skin.", "pvr.", "weather.", "service.subtitles.", "script.")
_HELPER_SCRIPTS = ("script.module.", "script.common.")


def plain_addon_name(name: str) -> str:
    """An addon.xml name as plain text: Kodi's formatting tags removed, [CR] read as a space, the spaces made single."""
    return " ".join(_NAME_TAG.sub("", _NAME_BREAK.sub(" ", name)).split())


def user_facing(addon_id: str) -> bool:
    """True for an addon a user knows by name, by its id: plugin.*, skin.*, pvr.*, weather.*, service.subtitles.*, and
    script.* except script.module.* and script.common.*. Ids are compared ignoring case."""
    lower = addon_id.lower()
    return lower.startswith(_USER_FACING) and not lower.startswith(_HELPER_SCRIPTS)


@dataclass(frozen=True)
class AddonInfo:
    addon_id: str  # as addon.xml spells it; the folder name when addon.xml is unusable
    folder: str  # the folder's name in addons/
    requires: Tuple[str, ...]  # every <requires><import addon=...>, in order, optional ones included
    binary: bool  # ships native code built for this device (rules.is_binary_addon)
    readable: bool = True  # False when addon.xml cannot be read or parsed (it may still be a binary addon)
    name: str = ""  # addon.xml's name, as plain text (plain_addon_name); "" when it has none or is unusable

    @property
    def label(self) -> str:
        """How the user reads the addon: its name, else its id."""
        return self.name or self.addon_id


def _addon_info(fs: FS, addon_dir: str, folder: str) -> Optional[AddonInfo]:
    """The addon in one addons/ folder; None when the folder holds no addon.xml."""
    xml_path = os.path.join(addon_dir, "addon.xml")
    if not fs.exists(xml_path):
        return None
    try:
        data = fs.read_bytes(xml_path)
        ident = addon_id(data)
        root = ET.fromstring(data)
        imports = (imp.get("addon", "").strip() for imp in root.findall("requires/import"))
        requires = tuple(name for name in imports if name)
        binary = is_binary_addon(data, fs.walk_files(addon_dir))
    except (OSError, ValueError, LookupError):  # unreadable, unparseable, no id, or an unknown encoding
        return AddonInfo(folder, folder, (), False, readable=False)
    return AddonInfo(ident, folder, requires, binary, name=plain_addon_name(root.get("name", "")))


def installed_addons(fs: FS, home: str) -> Dict[str, AddonInfo]:
    """Lower-cased addon id -> AddonInfo for every folder in home/addons/ that holds an addon.xml.

    addons/packages/ and addons/temp/ are Kodi's download caches and are skipped. A folder whose addon.xml cannot be
    read or parsed is keyed by its lower-cased folder name. Addons Kodi bundles (xbmc.python, skin.estuary, ...) live
    outside the home and are not listed.
    """
    addons = os.path.join(home, "addons")
    found = {}  # type: Dict[str, AddonInfo]
    for folder in fs.listdir(addons)[0]:
        if folder.lower() in _ADDON_CACHE_FOLDERS:
            continue
        info = _addon_info(fs, os.path.join(addons, folder), folder)
        if info is not None:
            found[info.addon_id.lower()] = info
    return found


def dependency_closure(roots: Iterable[str], installed: Dict[str, AddonInfo]) -> Set[str]:
    """The lower-cased ids of the installed roots and of every installed addon they require, directly or not.

    Ids that are not installed in the home (the ones Kodi bundles, like xbmc.python or skin.estuary) never enter, and
    neither do their requirements. A cycle of requirements ends.
    """
    seen = set()  # type: Set[str]
    queue = [r.lower() for r in roots if r]
    while queue:
        current = queue.pop()
        if current in seen or current not in installed:
            continue
        seen.add(current)
        queue.extend(req.lower() for req in installed[current].requires)
    return seen


# ---- what a smart reset keeps ----------------------------------------------------------------------


@dataclass(frozen=True)
class KeepChoice:
    """What a smart reset keeps of the user's own, because they left that part of the preset unticked."""

    skin: str = ""  # the user's current skin; "" when the preset's Skin is ticked
    languages: bool = False  # True: keep the installed resource.language.* addons
    addons: Tuple[str, ...] = ()  # the preset's addon ids whose rows are unticked, in preset order


def keep_choice_for(preset: Preset, ticked: Iterable[str], current_skin: str) -> KeepChoice:
    """The KeepChoice for a preset ticked as given: what the user did not tick stays as they have it.

    A part the preset does not have counts as unticked (a preset without a skin keeps the user's skin).
    """
    on = set(ticked)
    return KeepChoice(
        skin="" if PART_SKIN in on else current_skin,
        languages=PART_LANGUAGE not in on,
        addons=tuple(a.id for a in preset.addons if ADDON_PREFIX + a.id not in on),
    )


def _pinned(installed: Dict[str, AddonInfo]) -> Set[str]:
    """The installed addons every reset keeps, whatever was ticked: binary ones and ones with an unusable addon.xml."""
    return {key for key, info in installed.items() if info.binary or not info.readable}


def smart_keep(installed: Dict[str, AddonInfo], choice: KeepChoice) -> Set[str]:
    """The lower-cased ids a smart reset keeps: smart_remove's keep set.

    Always the wizard, repository.vagval and certifi, this device's binary addons and the folders whose addon.xml
    cannot be read; then what choice keeps (the current skin, the installed language resources, the unticked addon
    rows); each with the installed addons it depends on. The current skin's own id is in the set even when Kodi
    bundles the skin outside the home (skin.estuary).
    """
    pinned = _pinned(installed)
    roots = list(PROTECTED_ADDONS) + sorted(pinned) + [choice.skin]
    if choice.languages:
        roots.extend(key for key in installed if key.startswith(_LANGUAGE_RESOURCE))
    roots.extend(choice.addons)
    keep = dependency_closure(roots, installed) | pinned
    if choice.skin:
        keep.add(choice.skin.lower())
    return keep


def smart_preview(installed: Dict[str, AddonInfo], keep: Set[str]) -> Tuple[List[str], List[str]]:
    """(removed, kept): what a smart reset with this keep set removes, and what it keeps because the user chose to.

    Both are installed addon ids as addon.xml spells them, sorted ignoring case. kept leaves out the addons every reset
    keeps (protected, binary, unusable addon.xml).
    """
    wanted = {k.lower() for k in keep}
    always = _PROTECTED | _pinned(installed)
    removed = [info.addon_id for key, info in installed.items() if key not in wanted]
    kept = [info.addon_id for key, info in installed.items() if key in wanted and key not in always]
    return sorted(removed, key=str.lower), sorted(kept, key=str.lower)


def full_preview(installed: Dict[str, AddonInfo]) -> Tuple[List[str], List[str]]:
    """(removed, system): the installed addons a FULL reset removes, and this device's own addons it keeps (binary
    ones, and ones whose addon.xml cannot be read, which may be binary), as wipe_home decides. The wizard, its
    repository and certifi stay too and are in neither. Ids as addon.xml spells them, sorted ignoring case."""
    pinned = _pinned(installed)
    removed = [info.addon_id for key, info in installed.items() if key not in _PROTECTED and key not in pinned]
    system = [info.addon_id for key, info in installed.items() if key in pinned and key not in _PROTECTED]
    return sorted(removed, key=str.lower), sorted(system, key=str.lower)


# ---- the removals ----------------------------------------------------------------------------------


def smart_remove(fs: FS, home: str, temp: str, keep: Set[str]) -> ApplyReport:
    """Remove every addon whose id is not in keep, with its addon_data, and Kodi's caches (spec §6.4a, smart reset).

    keep holds addon ids (smart_keep), compared ignoring case. In order:
    1. addons/: a folder goes when its addon id (its folder name, when it holds no addon.xml) is not in keep;
       addons/packages/ and addons/temp/ are emptied. Whatever keep says, the protected addons and this device's binary
       addons stay, and so does a folder whose addon.xml cannot be read (reported in locked, as the wipe does).
    2. userdata/addon_data/: the entry of each addon removed in step 1 goes, matched by id ignoring case. Every other
       entry stays: a leftover of an addon that is gone already, and the data of an addon Kodi installed outside the
       home (on Linux and LibreELEC the binary addons, like pvr.iptvsimple, live in Kodi's own addons folder).
    3. userdata/Thumbnails/ and the texture database (clear_thumbnails), then Kodi's temp folder (clear_cache).

    Nothing else changes: guisettings.xml, favourites.xml, sources.xml, keymaps, playlists, profiles,
    advancedsettings.xml and the databases (the library and watched history) stay. removed_addons lists the removed
    addons as their addon.xml spells them (smart_preview's removed list, for the same home and keep); files that would
    not go are in locked.
    """
    wanted = {k.lower() for k in keep}
    locked = []  # type: List[str]
    removed = []  # type: List[str]

    addons = os.path.join(home, "addons")
    for name in fs.listdir(addons)[0]:
        path, lower = os.path.join(addons, name), name.lower()
        if lower in _ADDON_CACHE_FOLDERS:
            _clear(fs, path, lambda entry, is_folder: False, locked)
            continue
        if lower in _PROTECTED:
            continue
        info = _addon_info(fs, path, name)
        if info is None:  # no addon.xml: not an addon, only its folder name can keep it
            if lower not in wanted:
                locked.extend(fs.rmtree(path))
            continue
        if not info.readable:  # may be a binary addon: kept and reported
            locked.append(path)
            continue
        ident = info.addon_id.lower()
        if ident in wanted or ident in _PROTECTED or info.binary:
            continue
        locked.extend(fs.rmtree(path))
        removed.append(info.addon_id)

    gone = {ident.lower() for ident in removed}
    _clear(
        fs,
        os.path.join(home, "userdata", "addon_data"),
        lambda entry, is_folder: entry.lower() == _WIZARD or entry.lower() not in gone,
        locked,
    )
    clear_thumbnails(fs, home)
    clear_cache(fs, temp)
    return ApplyReport(locked=locked, removed_addons=removed)


def _guisettings_device_only(fs: FS, home: str) -> None:
    """Rewrite userdata/guisettings.xml to hold only the device's own settings (none there: an empty one).

    One that cannot be parsed is kept as guisettings.xml.vagval-broken, and the new one is empty.
    """
    path = os.path.join(home, "userdata", "guisettings.xml")
    existing = fs.read_bytes(path) if fs.exists(path) else None
    try:
        cleaned = device_settings_only(existing)
    except (ValueError, LookupError):  # unparseable, or an unknown encoding: Kodi cannot read it either
        fs.write_bytes(path + BROKEN_SUFFIX, existing or b"")  # never None here: None gives an empty file
        cleaned = device_settings_only(None)
    fs.write_bytes(path, cleaned)


def full_remove(fs: FS, home: str, temp: str) -> ApplyReport:
    """Leave the home with only the wizard, repository.vagval, certifi, the binary addons and the device's settings.

    In order: wipe_home (every other addon and all of userdata except guisettings.xml, profiles.xml, profiles/,
    peripheral_data/, the wizard's data and the Addons DB; a database that cannot be deleted is emptied), then
    guisettings.xml is cut down to the device's own settings (a corrupt one is kept as guisettings.xml.vagval-broken
    and replaced by an empty one), then Kodi's temp folder is emptied. Library, watched history, favourites, sources
    and every other Kodi setting go: the automatic backup holds them.
    """
    locked = []  # type: List[str]
    emptied = []  # type: List[str]
    wipe_home(fs, home, locked, emptied)
    _guisettings_device_only(fs, home)
    clear_cache(fs, temp)
    return ApplyReport(locked=locked, emptied=emptied)
