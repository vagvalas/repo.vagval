"""Package validator: the one gate a build or backup zip passes before it is published or installed.

The CI build check, the build maker, the packager's self-check and on-device staging all call validate_package,
so it never raises on a bad zip: every problem it finds, including a zip that cannot be read, becomes one
human-readable string. Pure Python, no Kodi imports; the zip is a real path (zipfile).
"""

import zipfile
from functools import partial
from typing import Dict, List, Optional, Set, Tuple

from .catalog import BuildEntry
from .keepmap import KeepMap, KeepmapError, find_filled, settings_db_members
from .manifest import Manifest, ManifestError, load_manifest
from .rules import (
    addon_id,
    backup_path_violation,
    build_path_violation,
    is_binary_addon,
    is_excluded_setting,
    is_safe_member,
)

# build.json, addon.xml, settings.xml and settings databases are read into memory; a member that claims to be
# bigger than this is reported instead of read, so a zip bomb cannot exhaust a small device.
MAX_MEMBER_BYTES = 64 * 1024 * 1024

# Folders under addons/ that are not addons (a package must not carry them at all; the path rules say so).
_NOT_ADDON_FOLDERS = ("packages", "temp")


class _Unreadable(Exception):
    """A zip member that cannot be read; the message says which and why."""


def _read(zf: zipfile.ZipFile, name: str) -> bytes:
    try:
        info = zf.getinfo(name)
        if info.file_size > MAX_MEMBER_BYTES:
            raise _Unreadable("%s is too large to check (%d bytes)" % (name, info.file_size))
        return zf.read(info)
    except _Unreadable:
        raise
    except Exception as exc:  # zipfile's failures vary: bad CRC, truncated data, unsupported compression, encryption
        raise _Unreadable("%s cannot be read: %s" % (name, exc))


def _name_problems(names: List[str]) -> List[str]:
    problems = []  # type: List[str]
    seen = set()  # type: Set[str]
    for name in names:
        if not is_safe_member(name):
            problems.append("unsafe path in the zip: %r" % name)
        if name in seen:
            # Two members of one name: a check would read one of them and an extractor could write the other.
            problems.append("duplicate member in the zip: %r" % name)
        seen.add(name)
    return problems


def _credential_problems(
    zf: zipfile.ZipFile, files: List[str], km: KeepMap, tmp_dir: Optional[str] = None
) -> List[str]:
    """Filled logins in a build. A login store that cannot be checked is a problem too: it may hold one."""
    problems = []  # type: List[str]
    for addon, keep in sorted(km.items()):
        try:
            found = find_filled(files, lambda name: _read(zf, name), {addon: keep}, tmp_dir=tmp_dir)
        except _Unreadable as exc:
            problems.append(str(exc))
        except (KeepmapError, LookupError, OSError) as exc:  # LookupError: an XML declaration with an unknown encoding
            problems.append("cannot check %s for logins: %s" % (addon, exc))
        else:
            problems.extend("filled login %s (a build must not carry logins)" % login for login in found)
    return problems


def _addon_members(safe_names: List[str]) -> Dict[str, List[str]]:
    """addon folder name -> the members below addons/<folder>/ (directory entries included)."""
    addons = {}  # type: Dict[str, List[str]]
    for name in safe_names:
        parts = name.split("/")
        # The rules compare paths case-insensitively because Windows and macOS file systems do, so Addons/x/ is addons/x/.
        if parts[0].lower() != "addons" or len(parts) < 3 or parts[1].lower() in _NOT_ADDON_FOLDERS:
            continue
        addons.setdefault(parts[1], []).append(name)
    return addons


def _addon_problems(zf: zipfile.ZipFile, addons: Dict[str, List[str]]) -> List[str]:
    problems = []  # type: List[str]
    for folder, members in sorted(addons.items()):
        # Normally one addon.xml; Addons/x/addon.xml and addons/x/addon.xml are the same file on Windows and macOS.
        xml_names = [m for m in members if m.split("/")[2:] == ["addon.xml"]]
        if not xml_names:
            problems.append("addons/%s/ has no addon.xml" % folder)
            continue
        files = [m for m in members if not m.endswith("/")]
        binary = False
        for xml_name in xml_names:
            try:
                xml = _read(zf, xml_name)
            except _Unreadable as exc:
                problems.append(str(exc))
                continue
            try:
                declared = addon_id(xml)
                binary = is_binary_addon(xml, files) or binary
            except (ValueError, LookupError) as exc:  # LookupError: an XML declaration with an unknown encoding
                problems.append("%s is unusable: %s" % (xml_name, exc))
                continue
            if declared != folder:
                problems.append("%s declares the addon id %r, not %r" % (xml_name, declared, folder))
        if binary:
            problems.append("%s is a binary addon (native code), which a package must not carry" % folder)
    return problems


def _enable_problems(addon_dirs: Set[str], manifest: Manifest) -> List[str]:
    enable = set(manifest.enable)
    problems = []  # type: List[str]
    for addon in sorted(enable - addon_dirs):
        problems.append("the manifest enables %s but addons/%s/ is not in the zip" % (addon, addon))
    for addon in sorted(addon_dirs - enable):
        problems.append("addons/%s/ is in the zip but the manifest does not enable %s" % (addon, addon))
    return problems


def _expected_problems(manifest: Manifest, expected: BuildEntry) -> List[str]:
    problems = []  # type: List[str]
    if manifest.kind != "build":
        problems.append("the package is a %s, but the catalog lists a build" % manifest.kind)
    for label, got, want in (
        ("id", manifest.id, expected.id),
        ("version", manifest.version, expected.version),
        ("kodi_min", manifest.kodi_min, expected.kodi_min),
        ("kodi_max", manifest.kodi_max, expected.kodi_max),
    ):
        if got != want:
            problems.append("manifest %s is %r, but the catalog says %r" % (label, got, want))
    return problems


def _validate(
    zf: zipfile.ZipFile, km: KeepMap, expected: Optional[BuildEntry], tmp_dir: Optional[str]
) -> Tuple[Optional[Manifest], List[str]]:
    names = [info.filename for info in zf.infolist()]
    problems = _name_problems(names)
    # Unsafe names are already reported; the checks below look only at names that are safe to look at.
    safe = [n for n in names if is_safe_member(n)]
    files = [n for n in safe if not n.endswith("/")]  # directory entries carry no data

    if "build.json" not in names:
        return None, problems + ["build.json is missing"]
    try:
        manifest = load_manifest(_read(zf, "build.json"))
    except _Unreadable as exc:
        return None, problems + [str(exc)]
    except ManifestError as exc:
        return None, problems + ["build.json is invalid: %s" % exc]

    if manifest.kind == "build":
        violation = partial(build_path_violation, settings_dbs=settings_db_members(km))
    else:
        violation = backup_path_violation
    for name in safe:
        reason = violation(name)
        if reason:
            problems.append("%s: %s" % (name, reason))
    if manifest.kind == "build":
        problems.extend(_credential_problems(zf, files, km, tmp_dir))

    addons = _addon_members(safe)
    problems.extend(_addon_problems(zf, addons))

    problems.extend(
        "manifest setting %s is a device or login setting, which a package must not carry" % key
        for key in sorted(manifest.settings)
        if is_excluded_setting(key)
    )
    if manifest.kind == "build":
        problems.extend(_enable_problems(set(addons), manifest))
    if expected is not None:
        problems.extend(_expected_problems(manifest, expected))
    return manifest, problems


def validate_package(
    zip_path: str, km: KeepMap, expected: Optional[BuildEntry] = None, tmp_dir: Optional[str] = None
) -> Tuple[Optional[Manifest], List[str]]:
    """Check a build or backup zip; returns (manifest, problems). An empty problem list means the package is valid.

    The manifest is returned whenever build.json could be loaded, even when other problems were found, and is None
    when it could not (so a caller must look at the problems, not at the manifest, to know whether to proceed).
    Checks, in order: the zip opens; every member name is safe; build.json loads; the member paths suit the kind
    (a build also carries no filled login from km); no addon is a binary addon; the manifest's settings carry no
    device or login setting; a build's addon folders are exactly its "enable" list; and, if expected is given, the
    manifest's id, version and Kodi range match that catalog entry.

    A settings database in a build is opened from a temporary copy (sqlite needs a real file); tmp_dir is the
    folder that copy is made in and removed from again. The default is the system temp folder, which is not
    writable on every device (Android, tvOS), so the wizard passes a folder of its own.
    """
    try:
        zf = zipfile.ZipFile(zip_path)
    except Exception as exc:  # BadZipFile, a missing file, and whatever else zipfile raises for a damaged one
        return None, ["cannot open the zip: %s" % exc]
    try:
        return _validate(zf, km, expected, tmp_dir)
    except Exception as exc:  # last resort: this gate must report a problem, never crash its caller
        return None, ["the package could not be checked: %s: %s" % (type(exc).__name__, exc)]
    finally:
        zf.close()
