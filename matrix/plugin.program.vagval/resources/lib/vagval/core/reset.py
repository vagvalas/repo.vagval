"""Wipe the Kodi home before a restore or a reset: the step that deletes the user's addons and userdata.

What the wipe never removes:
- addons/: the protected addons (rules.PROTECTED_ADDONS) and the binary addons installed on this device;
- userdata/: the wizard's data folder, guisettings.xml (the overlay is merged into it), profiles.xml and the
  profiles/ it lists, peripheral_data/ and Kodi's Database/Addons<N>.db (written, never deleted or replaced).

A file that cannot be removed (Windows locks open databases and loaded DLLs) is reported in ApplyReport.locked and
the wipe carries on. The wipe empties a database in userdata/Database/ that cannot be deleted (Kodi keeps MyVideos,
MyMusic, Textures, ... open on Windows, where SQLite shares them for writing): an empty file is an empty database,
which Kodi fills again on its next start. Those are listed in ApplyReport.emptied; only one that cannot be emptied
either is locked.

Kodi-visible I/O goes through the FS passed in. Pure Python, no Kodi imports.
"""

import os
import re
from dataclasses import dataclass, field
from typing import Callable, List

from .. import ADDON_ID
from .fs import FS
from .rules import PROTECTED_ADDONS, is_binary_addon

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
