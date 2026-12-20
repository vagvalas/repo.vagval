"""The packager: a Kodi profile folder -> an on-device backup zip.

A backup is a same-device rollback: the addons without binaries and nearly all of userdata, minus caches (an addon
database whose file name says "cache" is left out; every other one, an addon's own watched list or favourites, is
kept with its SQLite sidecars). It carries a build.json manifest and is checked with validate_package before it is
handed back, so a zip that comes out of here always passes the same gate it will meet later.

Members are streamed into the zip in chunks (FS.iter_chunks), so a large file is never held in memory whole.

Profile files are read through the FS passed in (on a device that is xbmcvfs); only the zip being written and
SQLite files are touched with real paths. SQLite files are worked on as temporary copies, never in place, so the
profile is never modified. Pure Python, no Kodi imports.
"""

import hashlib
import os
import posixpath
import re
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from dataclasses import dataclass, field
from functools import partial
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

from .fs import FS, _join
from .keepmap import KeepMap, settings_db_members
from .manifest import KINDS, Manifest, dump_manifest
from .overlay import extract_overlay
from .rules import (
    addon_id,
    backup_path_violation,
    is_addon_database,
    is_binary_addon,
    is_repository_addon,
    is_safe_member,
)
from .validate import validate_package

DEFAULT_SKIN = "skin.estuary"

# Under addons/, never copied: Kodi's download and scratch folders, and the wizard itself (a restore must not
# replace the running wizard). Compared case-insensitively, like the path rules.
_SKIPPED_ADDON_FOLDERS = ("packages", "temp", "plugin.program.vagval")
_WIZARD_DATA = "userdata/addon_data/plugin.program.vagval/"
_ADDONS_DB = re.compile(r"Addons(\d+)\.db\Z", re.IGNORECASE)
_SQLITE_SIDECAR = re.compile(r"-(wal|shm|journal)\Z", re.IGNORECASE)
_CACHE = "cache"  # an addon database whose file name holds this (any case) is a cache: never in a backup

# One fixed time and mode for every member, so the same profile always gives the same zip.
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
_ZIP_MODE = 0o644 << 16
_CHUNK = 1024 * 1024


@dataclass
class PackageMeta:
    kind: str  # "backup"
    id: str
    version: str
    kodi_min: str
    kodi_max: str
    name: str = ""


@dataclass
class PackageReport:
    manifest: Manifest
    zip_path: str
    size: int
    sha256: str
    overlay: Dict[str, str]
    skipped: List[str] = field(default_factory=list)  # "<path>: <why>" for addon folders and files left out as unusable


class PackageError(Exception):
    """Packaging stopped. problems says why."""

    def __init__(self, problems: List[str]):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems) or "packaging failed")


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---- planning --------------------------------------------------------------------------------------


@dataclass
class _Plan:
    files: List[Tuple[str, str]]  # (source path, zip member name), sorted by member name
    binary_addons: List[str]
    addons: List[str]  # ids of the addons that are copied
    repositories: List[str]  # the copied ones that are repository addons
    skipped: List[str]


def _check_kind(kind: str) -> None:
    if kind not in KINDS:
        raise PackageError(["unknown package kind %r (expected one of %s)" % (kind, ", ".join(KINDS))])


def _backup_violation(name: str, settings_dbs: Set[str]) -> Optional[str]:
    """Why a profile file stays out of a backup: the validator's backup rule, plus the addon cache databases (a backup
    is userdata minus caches): an addon database, or one of its sidecars, whose file name holds "cache" in any case
    (Fen Light's maincache.db). Every other addon database stays, with its sidecars: it is the addon's own data (a
    watched list, favourites), copied as it is, and its -wal may hold changes not yet in it. A settings database the
    keepmap lists always stays."""
    reason = backup_path_violation(name)
    if reason:
        return reason
    database = _SQLITE_SIDECAR.sub("", name)
    if is_addon_database(name) and database not in settings_dbs and _CACHE in posixpath.basename(database).lower():
        return "addon cache database"
    return None


def _violation_check(kind: str, km: KeepMap) -> Callable[[str], Optional[str]]:
    """The path rule a package of this kind is planned with: the validator's backup rule, and the addon caches left
    out, which the validator does not require (so older backups still restore)."""
    return partial(_backup_violation, settings_dbs=settings_db_members(km))


def _compiled_python(member: str) -> bool:
    """True for Python bytecode (a __pycache__ folder, *.pyc, *.pyo), which no package carries: each device's Python
    writes its own."""
    lower = member.lower()
    return "__pycache__" in lower.split("/")[:-1] or lower.endswith((".pyc", ".pyo"))


def _plan_addon(
    fs: FS, addons_dir: str, folder: str, violation: Callable[[str], Optional[str]]
) -> Tuple[str, List[Tuple[str, str]], bool, bool]:
    """(why the folder cannot be packaged or "", its (source, member) pairs, is binary, is repository)."""
    root = _join(addons_dir, folder)
    names = fs.walk_files(root)
    if "addon.xml" not in names:
        return "no readable addon.xml", [], False, False
    try:
        xml = fs.read_bytes(_join(root, "addon.xml"))
    except OSError:
        return "no readable addon.xml", [], False, False
    try:
        declared = addon_id(xml)
        binary = is_binary_addon(xml, names)
        repository = is_repository_addon(xml)
    except (ValueError, LookupError) as exc:  # LookupError: an XML declaration with an unknown encoding
        return "unusable addon.xml: %s" % exc, [], False, False
    if declared != folder:  # the validator checks this too: Kodi would not load such an addon
        return "addon.xml declares the addon id %r" % declared, [], False, False
    if binary:
        return "", [], True, False
    pairs = []  # type: List[Tuple[str, str]]
    for name in names:
        member = "addons/%s/%s" % (folder, name)
        if not is_safe_member(member):
            return "unsafe file name %s" % name, [], False, False
        if not violation(member) and not _compiled_python(member):  # a log file and bytecode are left out
            pairs.append((_join(root, name), member))
    return "", pairs, False, repository


def _userdata_members(fs: FS, home: str) -> List[str]:
    """Names of the files below userdata/ a package of this kind may need to look at, as "userdata/..." POSIX names.

    Folders that can never be carried are not listed (Thumbnails can hold tens of thousands of files). The path rules
    still make the final decision.
    """
    userdata = _join(home, "userdata")
    folders, files = fs.listdir(userdata)
    names = list(files)
    for folder in folders:
        if folder.lower() == "thumbnails":
            continue
        names.extend("%s/%s" % (folder, name) for name in fs.walk_files(_join(userdata, folder)))
    return ["userdata/" + name for name in names]


def _plan(fs: FS, home: str, kind: str, km: KeepMap) -> _Plan:
    _check_kind(kind)
    violation = _violation_check(kind, km)
    files = []  # type: List[Tuple[str, str]]
    binary_addons = []  # type: List[str]
    addons = []  # type: List[str]
    repositories = []  # type: List[str]
    skipped = []  # type: List[str]

    addons_dir = _join(home, "addons")
    for folder in fs.listdir(addons_dir)[0]:
        if folder.lower() in _SKIPPED_ADDON_FOLDERS:
            continue
        problem, pairs, binary, repository = _plan_addon(fs, addons_dir, folder, violation)
        if problem:
            skipped.append("addons/%s: %s" % (folder, problem))
        elif binary:
            binary_addons.append(folder)
        else:
            addons.append(folder)
            files.extend(pairs)
            if repository:
                repositories.append(folder)

    for member in _userdata_members(fs, home):
        if member.lower().startswith(_WIZARD_DATA):
            continue
        if not is_safe_member(member):
            skipped.append("%s: unsafe path" % member)
        elif not violation(member) and not _compiled_python(member):
            files.append((_join(home, member), member))

    return _Plan(
        files=sorted(files, key=lambda pair: pair[1]),
        binary_addons=sorted(binary_addons),
        addons=sorted(addons),
        repositories=sorted(repositories),
        skipped=sorted(skipped),
    )


def plan_files(fs: FS, home: str, kind: str, km: KeepMap) -> Tuple[List[Tuple[str, str]], List[str]]:
    """What a package of this kind would carry: the (source path, zip member name) pairs sorted by member name, and
    the binary addon ids that are left out.

    Raises PackageError for an unknown kind. Addon folders that cannot be packaged are left out here; build_package
    reports them.
    """
    plan = _plan(fs, home, kind, km)
    return plan.files, plan.binary_addons


def estimate_size(fs: FS, home: str, kind: str, km: KeepMap) -> int:
    """Bytes of the files plan_files lists: what the zip is made from, before compression and scrubbing."""
    return sum(fs.size(source) for source, _member in plan_files(fs, home, kind, km)[0])


# ---- staging what goes into the zip ------------------------------------------------------------------


class _Staging:
    """The zip's members: each is the profile's own file, streamed in chunks."""

    def __init__(self, fs: FS, files: List[Tuple[str, str]]):
        self._fs = fs
        self._source = {member: source for source, member in files}

    def members(self) -> List[str]:
        return sorted(self._source)

    def matching(self, member: str) -> List[str]:
        """Members named like this one, ignoring case (find_filled matches that way, as Windows and Android do)."""
        return [name for name in self._source if name.lower() == member.lower()]

    def size(self, member: str) -> int:
        """The member's size as far as it is known before it is read (the zip decides on zip64 from it)."""
        return self._fs.size(self._source[member])

    def chunks(self, member: str) -> Iterator[bytes]:
        """The member in pieces of at most _CHUNK bytes; PackageError when it cannot be read."""
        try:
            for chunk in self._fs.iter_chunks(self._source[member], _CHUNK):
                yield chunk
        except OSError as exc:
            raise PackageError(["cannot read %s: %s" % (member, exc)])

def _copy_database(fs: FS, source: str, folder: str) -> str:
    """Copy a SQLite file, and the -wal / -journal that hold changes not yet in it, to folder. Returns the copy's path.

    The copy is a snapshot SQLite can open on its own; the original is only ever read.
    """
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "database.db")
    with open(path, "wb") as fh:
        fh.write(fs.read_bytes(source))
    for suffix in ("-wal", "-journal"):
        if fs.exists(source + suffix):
            with open(path + suffix, "wb") as fh:
                fh.write(fs.read_bytes(source + suffix))
    return path


# ---- manifest data -----------------------------------------------------------------------------------


def _read_overlay(fs: FS, home: str) -> Dict[str, str]:
    """The settings overlay from guisettings.xml; none when the profile has no guisettings.xml.

    A backup carries the file itself, so a guisettings.xml that cannot be used only goes without an overlay.
    """
    path = _join(home, "userdata/guisettings.xml")
    if not fs.exists(path):
        return {}
    try:
        return extract_overlay(fs.read_bytes(path))
    except (OSError, ValueError, LookupError) as exc:
        return {}


def _origins(fs: FS, home: str, addons: Set[str], workdir: str) -> Dict[str, str]:
    """addon id -> the repository it was installed from, for the given ids, from the newest Addons<N>.db.

    Best effort: no database, or one that cannot be read, means no origins.
    """
    database = _join(home, "userdata/Database")
    newest = None  # type: Optional[Tuple[int, str]]
    for name in fs.listdir(database)[1]:
        match = _ADDONS_DB.match(name)
        if match and (newest is None or int(match.group(1)) > newest[0]):
            newest = (int(match.group(1)), name)
    if newest is None:
        return {}
    try:
        copy = _copy_database(fs, _join(database, newest[1]), os.path.join(workdir, "origins"))
        with closing(sqlite3.connect(copy)) as conn:
            rows = conn.execute("SELECT addonID, origin FROM installed").fetchall()
    except (OSError, sqlite3.Error):
        return {}
    return {addon: origin for addon, origin in rows if addon in addons and isinstance(origin, str) and origin}


# ---- the zip -----------------------------------------------------------------------------------------


def _write_zip(path: str, staging: _Staging, manifest_bytes: bytes) -> None:
    """Each member is streamed in through ZipFile.open(info, "w"). The bytes are the ones writestr would write: it
    goes through the same open(), with file_size set first, which decides whether the member needs zip64."""
    members = staging.members() + ["build.json"]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for member in sorted(members):
            info = zipfile.ZipInfo(member, _ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = _ZIP_MODE
            if member == "build.json":
                info.file_size = len(manifest_bytes)
                chunks = iter([manifest_bytes])  # type: Iterator[bytes]
            else:
                info.file_size = staging.size(member)
                chunks = staging.chunks(member)
            with zf.open(info, "w") as dest:
                for chunk in chunks:
                    dest.write(chunk)


def build_package(
    fs: FS,
    home: str,
    out_zip: str,
    meta: PackageMeta,
    km: KeepMap,
    tmp_dir: Optional[str] = None,
) -> PackageReport:
    """Package the Kodi profile at home as meta.kind says, and write it to out_zip.

    A backup keeps the user's logins. Any failure (a file that cannot be read or written, a problem the final
    validate_package check finds) is a PackageError and no zip is written. out_zip is only replaced by a zip that
    passed the check.

    Everything in the profile, SQLite files included, is read through fs and never modified; SQLite files are opened
    as copies in a temporary folder made under tmp_dir (default: the system temp folder) and removed again, so home
    need not be a real path. out_zip is a real path.
    """
    try:
        plan = _plan(fs, home, meta.kind, km)  # also checks meta.kind
    except OSError as exc:
        raise PackageError(["cannot read the profile: %s" % exc])
    settings = _read_overlay(fs, home)
    staging = _Staging(fs, plan.files)
    try:
        workdir = tempfile.mkdtemp(prefix="vagval-", dir=tmp_dir)
    except OSError as exc:
        raise PackageError(["cannot write the package: %s" % exc])
    part = out_zip + ".part"
    try:
        manifest = Manifest(
            kind=meta.kind,
            id=meta.id,
            version=meta.version,
            kodi_min=meta.kodi_min,
            kodi_max=meta.kodi_max,
            skin=settings.get("lookandfeel.skin", DEFAULT_SKIN),
            binary_addons=plan.binary_addons,
            enable=plan.addons,
            origins=_origins(fs, home, set(plan.addons), workdir),
            settings=settings,
            repositories=plan.repositories,
            name=meta.name,
        )

        try:
            parent = os.path.dirname(out_zip)
            if parent:
                os.makedirs(parent, exist_ok=True)
            _write_zip(part, staging, dump_manifest(manifest))
            problems = validate_package(part, km)[1]
            if problems:
                raise PackageError(problems)
            size, digest = os.path.getsize(part), sha256_file(part)
            os.replace(part, out_zip)
        except OSError as exc:  # disk full, a folder that cannot be made, a destination that cannot be replaced
            raise PackageError(["cannot write the package: %s" % exc])
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        try:
            if os.path.exists(part):
                os.remove(part)
        except OSError:
            pass

    return PackageReport(
        manifest=manifest,
        zip_path=out_zip,
        size=size,
        sha256=digest,
        overlay=dict(settings),
        skipped=plan.skipped,
    )
