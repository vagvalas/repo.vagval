"""The packager: a Kodi profile folder -> a public build zip, or an on-device backup zip.

A build is what the build maker publishes: addons without binaries, the allowlisted part of userdata, the
owner's settings as an overlay, and no logins. A backup is a same-device rollback: the same addons and nearly all
of userdata, minus caches (addon databases other than the keepmap's settings databases are left out of both). Both
carry a build.json manifest and both are checked with validate_package before they are handed back, so a zip that
comes out of here always passes the same gate it will meet later.

Members are streamed into the zip in chunks (FS.iter_chunks), so a large file is never held in memory whole.

Profile files are read through the FS passed in (on a device that is xbmcvfs); only the zip being written and
SQLite files are touched with real paths. SQLite files are worked on as temporary copies, never in place, so the
profile is never modified. Pure Python, no Kodi imports.
"""

import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from contextlib import closing
from dataclasses import dataclass, field
from functools import partial
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

from .fs import FS, _join
from .keepmap import (
    KeepMap,
    KeepmapError,
    find_filled,
    scrub_settings_db,
    scrub_settings_xml,
    settings_db_members,
)
from .manifest import KINDS, Manifest, dump_manifest
from .overlay import extract_overlay
from .rules import (
    ALLOWED_USERDATA,
    addon_id,
    backup_path_violation,
    build_path_violation,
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
# The folders of userdata/ a build may carry (the allowlist's "everything below" entries).
_BUILD_USERDATA_FOLDERS = tuple(rule.split("/")[1] for rule in ALLOWED_USERDATA if rule.endswith("/"))
_ADDONS_DB = re.compile(r"Addons(\d+)\.db\Z", re.IGNORECASE)
_SQLITE_SIDECAR = re.compile(r"-(wal|shm|journal)\Z", re.IGNORECASE)

# One fixed time and mode for every member, so the same profile always gives the same zip.
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
_ZIP_MODE = 0o644 << 16
_CHUNK = 1024 * 1024


@dataclass
class PackageMeta:
    kind: str  # "build" or "backup"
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
    scrubbed: List[str]  # "addon:setting" entries (or "addon:file name") that were removed from a build
    overlay: Dict[str, str]
    skipped: List[str] = field(default_factory=list)  # "<path>: <why>" for addon folders and files left out as unusable
    suspects: List[str] = field(default_factory=list)  # what allow_suspect let through as it is (see find_suspects)


class PackageError(Exception):
    """Packaging stopped. problems says why.

    credentials is True when a build holds filled logins and scrub was off, or what looks like logins the keepmap
    does not list and allow_suspect was off; suspect is True for the second (problems are then find_suspects').
    """

    def __init__(self, problems: List[str], credentials: bool = False, suspect: bool = False):
        self.problems = list(problems)
        self.credentials = credentials
        self.suspect = suspect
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
    is userdata minus caches). A settings database the keepmap lists stays, with its sidecars: a backup copies it as it
    is, and its -wal may hold changes not yet in it."""
    reason = backup_path_violation(name)
    if reason:
        return reason
    if is_addon_database(name) and _SQLITE_SIDECAR.sub("", name) not in settings_dbs:
        return "addon database that is not a settings database"
    return None


def _violation_check(kind: str, km: KeepMap) -> Callable[[str], Optional[str]]:
    """The path rule a package of this kind is planned with. For a build it is the validator's; a backup also leaves
    the addon caches out, which the validator does not require (so older backups still restore)."""
    if kind == "build":
        return partial(build_path_violation, settings_dbs=settings_db_members(km))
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


def _userdata_members(fs: FS, home: str, kind: str) -> List[str]:
    """Names of the files below userdata/ a package of this kind may need to look at, as "userdata/..." POSIX names.

    Folders that can never be carried are not listed (Thumbnails can hold tens of thousands of files; a build only
    looks at the folders its allowlist names). The path rules still make the final decision.
    """
    userdata = _join(home, "userdata")
    folders, files = fs.listdir(userdata)
    names = list(files)
    for folder in folders:
        if folder.lower() == "thumbnails" or (kind == "build" and folder not in _BUILD_USERDATA_FOLDERS):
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

    for member in _userdata_members(fs, home, kind):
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
    """The zip's members. Each is the profile's own file, unless a settings database has been copied out for
    consolidation or scrubbing, a settings.xml has been scrubbed, or a login file has been dropped."""

    def __init__(self, fs: FS, files: List[Tuple[str, str]]):
        self._fs = fs
        self._source = {member: source for source, member in files}
        self._local = {}  # type: Dict[str, str]  # member -> real path of a temporary copy that replaces it
        self._data = {}  # type: Dict[str, bytes]  # member -> bytes that replace it

    def members(self) -> List[str]:
        return sorted(self._source)

    def matching(self, member: str) -> List[str]:
        """Members named like this one, ignoring case (find_filled matches that way, as Windows and Android do)."""
        return [name for name in self._source if name.lower() == member.lower()]

    def read(self, member: str) -> bytes:
        if member in self._data:
            return self._data[member]
        try:
            if member in self._local:
                with open(self._local[member], "rb") as fh:
                    return fh.read()
            return self._fs.read_bytes(self._source[member])
        except OSError as exc:
            raise PackageError(["cannot read %s: %s" % (member, exc)])

    def size(self, member: str) -> int:
        """The member's size as far as it is known before it is read (the zip decides on zip64 from it)."""
        if member in self._data:
            return len(self._data[member])
        if member in self._local:
            return os.path.getsize(self._local[member])
        return self._fs.size(self._source[member])

    def chunks(self, member: str) -> Iterator[bytes]:
        """The member in pieces of at most _CHUNK bytes; PackageError when it cannot be read."""
        try:
            if member in self._data:
                yield self._data[member]
            elif member in self._local:
                with open(self._local[member], "rb") as fh:
                    for chunk in iter(lambda: fh.read(_CHUNK), b""):
                        yield chunk
            else:
                for chunk in self._fs.iter_chunks(self._source[member], _CHUNK):
                    yield chunk
        except OSError as exc:
            raise PackageError(["cannot read %s: %s" % (member, exc)])

    def source(self, member: str) -> str:
        return self._source[member]

    def use_copy(self, member: str, path: str) -> None:
        self._local[member] = path

    def local_path(self, member: str) -> str:
        return self._local[member]

    def replace(self, member: str, data: bytes) -> None:
        self._data[member] = data

    def drop(self, member: str) -> None:
        for table in (self._source, self._local, self._data):
            table.pop(member, None)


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


def _consolidated_copy(fs: FS, source: str, folder: str) -> str:
    """A copy of a settings database that holds everything in one file: changes from its -wal are merged in and
    the file is left in rollback-journal mode, so it needs no sidecar to be read.

    The copy is also compacted with secure_delete on, whether or not a login is filled in it now: a login the owner
    logged out of is only overwritten logically, and its old bytes would still sit on a freed page of the zipped file.
    """
    path = _copy_database(fs, source, folder)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
        conn.execute("PRAGMA journal_mode = DELETE").fetchall()
        conn.execute("PRAGMA secure_delete = ON").fetchall()
        conn.execute("VACUUM")
    return path


def _stage_settings_databases(fs: FS, staging: _Staging, km: KeepMap, workdir: str) -> None:
    wanted = settings_db_members(km)
    for index, member in enumerate(name for name in staging.members() if name in wanted):
        try:
            copy = _consolidated_copy(fs, staging.source(member), os.path.join(workdir, "db%d" % index))
        except (OSError, sqlite3.Error) as exc:
            raise PackageError(["cannot read the settings database %s: %s" % (member, exc)])
        staging.use_copy(member, copy)


def _find_logins(staging: _Staging, km: KeepMap, workdir: str) -> List[str]:
    """Filled logins as "addon:setting". Anything that cannot be checked stops the build: it may hold a login."""
    try:
        return find_filled(staging.members(), staging.read, km, workdir)
    except (KeepmapError, ValueError, LookupError, OSError) as exc:
        # ValueError: a multi-byte XML encoding; LookupError: an unknown one
        raise PackageError(["cannot check for logins: %s" % exc])


def _scrub_logins(staging: _Staging, km: KeepMap, filled: List[str]) -> None:
    """Take the filled logins out of the staged members: elements out of settings.xml, rows back to their default
    in a settings database (on the temporary copy), a login file left out of the zip."""
    by_addon = {}  # type: Dict[str, List[str]]
    for item in filled:
        addon, _separator, setting = item.partition(":")
        by_addon.setdefault(addon, []).append(setting)
    base = "userdata/addon_data/%s/"
    try:
        for addon, settings in sorted(by_addon.items()):
            entry = km[addon]
            if entry.store == "file":
                for name in settings:
                    for member in staging.matching(base % addon + name):
                        staging.drop(member)
            elif entry.store == "xml":
                for member in staging.matching(base % addon + "settings.xml"):
                    staging.replace(member, scrub_settings_xml(staging.read(member), settings))
            else:
                for member in staging.matching(base % addon + entry.db):
                    scrub_settings_db(staging.local_path(member), entry)
    except (KeepmapError, ValueError, LookupError, OSError) as exc:
        raise PackageError(["cannot remove the logins: %s" % exc])


# ---- suspect logins ----------------------------------------------------------------------------------

# A setting id that names some kind of login, and a value that is a switch or a number rather than one.
_SUSPECT_SETTING_ID = re.compile(r"token|secret|passw|apikey|api_key|auth|refresh|cookie|session", re.IGNORECASE)
_NOT_A_LOGIN_VALUE = re.compile(r"(true|false|[+-]?\d+(\.\d+)?)\Z", re.IGNORECASE)
_ADDON_SETTINGS = re.compile(r"userdata/addon_data/([^/]+)/settings\.xml\Z", re.IGNORECASE)
# An address with a user name and password in it: smb://user:pass@nas/..., http://user:pass@proxy:8080/...
_ADDRESS_LOGIN = re.compile(rb"[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@", re.IGNORECASE)
# advancedsettings.xml pointing Kodi's library at a MySQL server, with its user name and password.
_DATABASE_SECTION = re.compile(rb"<(videodatabase|musicdatabase)\b", re.IGNORECASE)


def _suspect_settings(addon: str, data: bytes, km: KeepMap) -> List[str]:
    """"addon:setting" for each setting of an addon's settings.xml that looks like a filled login and that the
    keepmap does not list. Raises ET.ParseError, ValueError or LookupError for XML that cannot be read."""
    entry = km.get(addon)
    listed = set(entry.settings) if entry is not None and entry.store == "xml" else set()  # type: Set[str]
    found = []  # type: List[str]
    for setting in ET.fromstring(data).iter("setting"):
        setting_id = setting.get("id") or ""
        if setting_id in listed or setting.get("default") == "true" or not _SUSPECT_SETTING_ID.search(setting_id):
            continue
        value = setting.get("value")
        value = (value if value is not None else setting.text or "").strip()
        if value and not _NOT_A_LOGIN_VALUE.match(value):
            found.append("%s:%s" % (addon, setting_id))
    return found


def find_suspects(members: List[str], read: Callable[[str], bytes], km: KeepMap) -> List[str]:
    """What looks like a login in a build's files although the keepmap does not list it, sorted. Checked by the build
    maker only (never by validate_package, so devices and the CI check do not start refusing older zips):

    - a setting of an addon's userdata/addon_data/<id>/settings.xml whose id names a login (token, secret, passw,
      apikey, api_key, auth, refresh, cookie, session; any case) and whose value is set (not marked default, not
      blank, not true/false, not a number), as "addon:setting"; a settings.xml that cannot be read as XML is one too;
    - an address with a user name and password (scheme://user:pass@) in a userdata XML or JSON file, as "path: why";
    - a <videodatabase> or <musicdatabase> section in userdata/advancedsettings.xml, as "path: why".

    No value is ever part of what is returned.
    """
    found = set()  # type: Set[str]
    for member in members:
        lower = member.lower()
        if not lower.startswith("userdata/") or not lower.endswith((".xml", ".json")):
            continue
        data = read(member)
        addon_settings = _ADDON_SETTINGS.match(member)
        if addon_settings:
            try:
                found.update(_suspect_settings(addon_settings.group(1), data, km))
            except (ET.ParseError, ValueError, LookupError) as exc:  # LookupError: an unknown encoding
                found.add("%s: cannot be checked for logins (%s)" % (member, exc))
        if _ADDRESS_LOGIN.search(data):
            found.add("%s: has an address with a user name and password in it" % member)
        if lower == "userdata/advancedsettings.xml" and _DATABASE_SECTION.search(data):
            found.add("%s: has a <videodatabase> or <musicdatabase> section (a database login)" % member)
    return sorted(found)


# ---- manifest data -----------------------------------------------------------------------------------


def _read_overlay(fs: FS, home: str, kind: str) -> Dict[str, str]:
    """The settings overlay from guisettings.xml; none when the profile has no guisettings.xml.

    A guisettings.xml that cannot be used stops a build (its owner expects the settings to be carried). A backup
    carries the file itself, so it only goes without an overlay.
    """
    path = _join(home, "userdata/guisettings.xml")
    if not fs.exists(path):
        return {}
    try:
        return extract_overlay(fs.read_bytes(path))
    except (OSError, ValueError, LookupError) as exc:
        if kind == "build":
            raise PackageError(["userdata/guisettings.xml is unusable: %s" % exc])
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
    scrub: bool = False,
    tmp_dir: Optional[str] = None,
    allow_suspect: bool = False,
) -> PackageReport:
    """Package the Kodi profile at home as meta.kind says, and write it to out_zip.

    A build refuses to carry filled logins: PackageError with credentials=True and the "addon:setting" entries as
    problems, unless scrub is True, which writes scrubbed copies instead and lists what was removed in the
    report's scrubbed. Then it refuses what only looks like a login the keepmap does not list (find_suspects):
    PackageError with credentials=True, suspect=True and those entries as problems, unless allow_suspect is True,
    which ships them as they are and lists them in the report's suspects. scrub and allow_suspect do nothing for a
    backup, which keeps the user's logins. Any other failure (including a file that cannot be read or written and a
    problem the final validate_package check finds) is a PackageError with credentials=False and no zip written.
    out_zip is only replaced by a zip that passed the check.

    Everything in the profile, SQLite files included, is read through fs and never modified; SQLite files are opened
    as copies in a temporary folder made under tmp_dir (default: the system temp folder) and removed again, so home
    need not be a real path. out_zip is a real path.
    """
    try:
        plan = _plan(fs, home, meta.kind, km)  # also checks meta.kind
    except OSError as exc:
        raise PackageError(["cannot read the profile: %s" % exc])
    settings = _read_overlay(fs, home, meta.kind)
    staging = _Staging(fs, plan.files)
    filled = []  # type: List[str]
    suspects = []  # type: List[str]
    try:
        workdir = tempfile.mkdtemp(prefix="vagval-", dir=tmp_dir)
    except OSError as exc:
        raise PackageError(["cannot write the package: %s" % exc])
    part = out_zip + ".part"
    try:
        if meta.kind == "build":
            _stage_settings_databases(fs, staging, km, workdir)
            filled = _find_logins(staging, km, workdir)
            if filled and not scrub:
                raise PackageError(filled, credentials=True)
            if filled:
                _scrub_logins(staging, km, filled)
            suspects = find_suspects(staging.members(), staging.read, km)
            if suspects and not allow_suspect:
                raise PackageError(suspects, credentials=True, suspect=True)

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
        scrubbed=sorted(filled),  # a build with filled logins and no scrub never gets here
        overlay=dict(settings),
        skipped=plan.skipped,
        suspects=suspects,
    )
