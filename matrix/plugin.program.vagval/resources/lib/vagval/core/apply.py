"""Restore a staged backup into the Kodi home: the step that deletes and replaces the user's addons and userdata.

It runs after the package was verified and staged (staging.stage) and after the automatic backup. The wipe itself
(and what it never removes) lives in reset.py; a file that cannot be written raises, and the installer then restores
the automatic backup.

Kodi-visible I/O goes through the FS passed in; only sqlite databases are opened by real path. Pure Python, no Kodi
imports.
"""

import os
import sqlite3
from typing import Dict, List

from .addondb import find_addons_db, mark_installed
from .fs import FS
from .manifest import Manifest, ManifestError, load_manifest
from .overlay import merge_overlay
from .record import WizardPaths
from .reset import _ADDONS_DB_FILE, _WIZARD, BROKEN_SUFFIX, ApplyReport, wipe_home

__all__ = ["ApplyReport", "BROKEN_SUFFIX", "apply_restore"]


def _path(root: str, rel: str) -> str:
    return os.path.join(root, *rel.split("/"))


# ---- what stays ------------------------------------------------------------------------------------


def _staged_member_skipped(rel: str) -> bool:
    """True for a staged file that is never copied: the manifest, the running wizard and its data, the Addons DB."""
    lower = rel.lower()
    parts = lower.split("/")
    if lower == "build.json" or parts[:2] == ["addons", _WIZARD] or parts[:3] == ["userdata", "addon_data", _WIZARD]:
        return True
    return len(parts) == 3 and parts[:2] == ["userdata", "database"] and bool(_ADDONS_DB_FILE.match(parts[2]))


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


def apply_restore(fs: FS, paths: WizardPaths, manifest: Manifest, now: str) -> ApplyReport:
    """Restore the backup staged in paths.staging (described by manifest) into paths.home.

    In order:
    1. Wipe addons/ and userdata/, keeping what reset.py lists (a database that cannot be deleted is emptied
       instead).
    2. Copy the staged files into the home, overwriting (never build.json, the wizard itself or an Addons DB).
    3. Merge manifest.settings into userdata/guisettings.xml; a corrupt one is kept as guisettings.xml.vagval-broken
       and replaced.
    4. Mark manifest.enable and manifest.repositories installed and enabled in the Addons DB, with their origins.

    The install record is not written here: the restore writes its own.

    Raises ValueError, with nothing changed, when paths.staging does not hold the package manifest describes. Any
    other exception (a file that cannot be written) leaves the home partly restored, for the caller to restore its
    backup.
    """
    _check_staged(fs, paths.staging, manifest)
    home = paths.home
    locked = []  # type: List[str]
    emptied = []  # type: List[str]
    wipe_home(fs, home, locked, emptied)
    _copy_staged(fs, paths.staging, home)
    _merge_settings(fs, home, manifest.settings)
    db_written = _mark_addons(fs, home, manifest, now)
    return ApplyReport(locked=locked, db_written=db_written, emptied=emptied)
