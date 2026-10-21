"""Apply a staged build or backup to the Kodi home: the step that deletes and replaces the user's addons and userdata.

It runs after the package was downloaded, verified and staged (staging.stage) and after the automatic backup. Modes:
- "fresh": wipe addons/ and userdata/, then install the build; keep files and logins are written back.
- "update": remove only the addons the previous version of the same build installed and this version dropped,
  then install the build over what is there; keep files and logins are written back.
- "restore": wipe like "fresh", then install a backup, which already holds the user's own files and logins.

What no mode ever removes:
- addons/: the protected addons (rules.PROTECTED_ADDONS) and the binary addons installed on this device;
- userdata/: the wizard's data folder, guisettings.xml (the overlay is merged into it), profiles.xml and the
  profiles/ it lists, peripheral_data/ and Kodi's Database/Addons<N>.db (written, never deleted or replaced).

A file that cannot be removed (Windows locks open databases and loaded DLLs) is reported in ApplyReport.locked and
the apply carries on. The wipe empties a database in userdata/Database/ that cannot be deleted (Kodi keeps MyVideos,
MyMusic, Textures, ... open on Windows, where SQLite shares them for writing): an empty file is an empty database,
which Kodi fills again on its next start. Those are listed in ApplyReport.emptied; only one that cannot be emptied
either is locked. A file that cannot be written raises: the installer then restores the automatic backup.

Kodi-visible I/O goes through the FS passed in; only sqlite databases are opened by real path. Pure Python, no Kodi
imports.
"""

import os
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from .. import ADDON_ID
from .addondb import find_addons_db, mark_installed
from .fs import FS
from .keepmap import KeepMap, SavedLogins, restore_logins
from .manifest import Manifest, ManifestError, load_manifest
from .overlay import merge_overlay
from .record import InstallRecord, WizardPaths, write_record
from .rules import PROTECTED_ADDONS, is_binary_addon

MODES = ("fresh", "update", "restore")

# Save data toggle -> the userdata/ file it keeps. Only these names are ever written from keep_files.
KEEP_FILES = {"favourites": "favourites.xml", "sources": "sources.xml", "advancedsettings": "advancedsettings.xml"}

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
# An addon id from install.json becomes a folder name: one plain path segment, nothing that climbs out of addons/.
_PLAIN_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*\Z")


@dataclass
class KeepOptions:
    logins: bool = True
    favourites: bool = True
    sources: bool = True
    advancedsettings: bool = False


@dataclass
class ApplyReport:
    locked: List[str]  # paths that could not be removed, and addon folders kept because addon.xml is unusable
    removed_addons: List[str]  # update: the addons removed because this version of the build dropped them
    pending_logins: SavedLogins  # logins whose store does not exist yet; first start retries them
    db_written: bool  # False when there is no usable Addons DB: first start enables the addons instead
    emptied: List[str] = field(default_factory=list)  # databases the wipe emptied because they could not be deleted


def _path(root: str, rel: str) -> str:
    return os.path.join(root, *rel.split("/"))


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


def _staged_member_skipped(rel: str) -> bool:
    """True for a staged file that is never copied: the manifest, the running wizard and its data, the Addons DB."""
    lower = rel.lower()
    parts = lower.split("/")
    if lower == "build.json" or parts[:2] == ["addons", _WIZARD] or parts[:3] == ["userdata", "addon_data", _WIZARD]:
        return True
    return len(parts) == 3 and parts[:2] == ["userdata", "database"] and bool(_ADDONS_DB_FILE.match(parts[2]))


# ---- removing --------------------------------------------------------------------------------------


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


def _wipe(fs: FS, home: str, locked: List[str], emptied: List[str]) -> None:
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


def _remove_dropped(
    fs: FS, home: str, manifest: Manifest, previous: Optional[InstallRecord], locked: List[str]
) -> List[str]:
    """Update: remove the addons the previous version of this build installed and this version no longer has."""
    if previous is None or previous.build_id != manifest.id:
        return []
    still_wanted = {addon.lower() for addon in manifest.enable + manifest.repositories}
    removed = []  # type: List[str]
    for addon in previous.addons:
        if not _PLAIN_ID.match(addon) or addon.lower() in still_wanted or addon in removed:
            continue
        addon_dir = os.path.join(home, "addons", addon)
        if not fs.isdir(addon_dir) or _protected(fs, addon_dir, addon, locked):
            continue
        stuck = fs.rmtree(addon_dir)
        if stuck:
            locked.extend(stuck)
        else:
            removed.append(addon)
    return removed


# ---- writing ---------------------------------------------------------------------------------------


def _copy_staged(fs: FS, staging: str, home: str) -> None:
    for rel in fs.walk_files(staging):
        if not _staged_member_skipped(rel):
            fs.copy(_path(staging, rel), _path(home, rel))


def _merge_settings(fs: FS, home: str, settings: Dict[str, str]) -> None:
    path = os.path.join(home, "userdata", "guisettings.xml")
    existing = fs.read_bytes(path) if fs.exists(path) else None
    try:
        merged = merge_overlay(existing, settings)
    except (ValueError, LookupError):
        if existing is None:
            raise
        # Kodi cannot read this file either: keep it for the user and start from Kodi's defaults plus the overlay.
        fs.write_bytes(path + BROKEN_SUFFIX, existing)
        merged = merge_overlay(None, settings)
    fs.write_bytes(path, merged)


def _restore_keep_data(fs: FS, home: str, km: KeepMap, saved: SavedLogins, keep_files: Dict[str, bytes]) -> SavedLogins:
    for key, file_name in KEEP_FILES.items():
        data = keep_files.get(key)
        if data is not None:
            fs.write_bytes(os.path.join(home, "userdata", file_name), data)
    return restore_logins(fs, home, saved, km)


def _mark_addons(fs: FS, home: str, manifest: Manifest, now: str) -> bool:
    db = find_addons_db(fs, os.path.join(home, "userdata", "Database"))
    if db is None:
        return False
    try:
        mark_installed(db, list(dict.fromkeys(manifest.enable + manifest.repositories)), manifest.origins, now)
    except sqlite3.Error:
        return False  # first start enables the addons through Kodi instead
    return True


def _check_staged(fs: FS, staging: str, manifest: Manifest) -> None:
    """Raise ValueError unless staging holds the package manifest describes (a wipe must have something to install)."""
    path = os.path.join(staging, "build.json")
    if not fs.exists(path):
        raise ValueError("nothing is staged in %s" % staging)
    try:
        staged = load_manifest(fs.read_bytes(path))
    except ManifestError as exc:
        raise ValueError("the staged build.json is unusable: %s" % exc)
    if (staged.kind, staged.id, staged.version) != (manifest.kind, manifest.id, manifest.version):
        raise ValueError(
            "the staged package is %s %s %s, not %s %s %s"
            % (staged.kind, staged.id, staged.version, manifest.kind, manifest.id, manifest.version)
        )


# ---- apply -----------------------------------------------------------------------------------------


def apply_install(
    fs: FS,
    paths: WizardPaths,
    manifest: Manifest,
    mode: str,
    previous: Optional[InstallRecord],
    km: KeepMap,
    saved_logins: SavedLogins,
    keep_files: Dict[str, bytes],
    now: str,
) -> ApplyReport:
    """Install the package staged in paths.staging (described by manifest) into paths.home.

    In order:
    1. fresh / restore: wipe addons/ and userdata/, keeping what the module docstring lists (a database that cannot
       be deleted is emptied instead).
    2. update: when previous is the same build, remove the addons it installed that this version dropped.
    3. Copy the staged files into the home, overwriting (never build.json, the wizard itself or an Addons DB).
    4. Merge manifest.settings into userdata/guisettings.xml; a corrupt one is kept as guisettings.xml.vagval-broken
       and replaced.
    5. fresh / update: write keep_files (KEEP_FILES keys -> file bytes) into userdata/, then saved_logins.
    6. Mark manifest.enable and manifest.repositories installed and enabled in the Addons DB, with their origins.
    7. Write the install record, complete=False.

    Raises ValueError, with nothing changed, for an unknown mode or when paths.staging does not hold the package
    manifest describes. Any other exception (a file that cannot be written) leaves the home partly installed, for
    the caller to restore its backup.
    """
    if mode not in MODES:
        raise ValueError("unknown install mode %r" % (mode,))
    _check_staged(fs, paths.staging, manifest)
    home = paths.home
    locked = []  # type: List[str]
    removed = []  # type: List[str]
    emptied = []  # type: List[str]
    if mode == "update":
        removed = _remove_dropped(fs, home, manifest, previous, locked)
    else:
        _wipe(fs, home, locked, emptied)
    _copy_staged(fs, paths.staging, home)
    _merge_settings(fs, home, manifest.settings)
    pending = {}  # type: SavedLogins
    if mode != "restore":
        pending = _restore_keep_data(fs, home, km, saved_logins, keep_files)
    db_written = _mark_addons(fs, home, manifest, now)
    write_record(
        fs,
        paths,
        InstallRecord(
            build_id=manifest.id,
            name=manifest.name,
            version=manifest.version,
            kodi_min=manifest.kodi_min,
            kodi_max=manifest.kodi_max,
            addons=list(manifest.enable),
            installed_at=now,
            complete=False,
        ),
    )
    return ApplyReport(
        locked=locked, removed_addons=removed, pending_logins=pending, db_written=db_written, emptied=emptied
    )
