"""Staging: unpack a downloaded, checksum-verified build (or backup) zip into a staging folder, or leave nothing.

stage() validates the package, checks that it suits the running Kodi and writes its files through the FS (on a
device xbmcvfs). If anything fails, the staging folder is removed again and nothing else was touched: the install
flow relies on that to be able to say "nothing changed". The zip itself is a real path (zipfile). Pure Python, no
Kodi imports.
"""

import os
import zipfile
from typing import List, Optional

from .catalog import BuildEntry
from .fs import FS
from .keepmap import KeepMap
from .manifest import Manifest
from .rules import is_safe_member
from .validate import validate_package
from .versions import in_range

_STUCK_SHOWN = 3  # paths named in the message when the staging folder cannot be emptied


class StagingError(Exception):
    """The package could not be staged. problems are human-readable reasons; the exception behind them is __cause__."""

    def __init__(self, problems: List[str]):
        super().__init__(problems)
        self.problems = list(problems)

    def __str__(self) -> str:
        return "; ".join(self.problems)


def _discard(fs: FS, staging_dir: str) -> List[str]:
    """Remove the staging folder; returns what could not be removed. Never raises: another error is on its way."""
    try:
        return list(fs.rmtree(staging_dir))
    except Exception:
        return [staging_dir]


def _unpack(zip_path: str, fs: FS, staging_dir: str) -> None:
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if info.is_dir():  # a folder entry carries no data
                continue
            if not is_safe_member(name):  # validation already refused these; nothing is written for one that slipped by
                raise StagingError(["unsafe path in the zip: %r" % name])
            try:
                data = zf.read(info)
            except Exception as exc:  # bad CRC, truncated or unsupported data: validation reads only some members
                raise StagingError(["%s cannot be read from the zip: %s" % (name, exc)]) from exc
            try:
                fs.write_bytes(os.path.join(staging_dir, *name.split("/")), data)
            except Exception as exc:  # typically a full disk
                raise StagingError(["cannot write %s: %s" % (name, exc)]) from exc


def _stage(
    zip_path: str,
    fs: FS,
    staging_dir: str,
    km: KeepMap,
    kodi_version: str,
    expected: Optional[BuildEntry],
    tmp_dir: Optional[str],
) -> Manifest:
    stuck = fs.rmtree(staging_dir)
    if stuck:  # unpacking on top of what is left would install files that are not in this package
        shown = ", ".join(stuck[:_STUCK_SHOWN])
        if len(stuck) > _STUCK_SHOWN:
            shown += " and %d more" % (len(stuck) - _STUCK_SHOWN)
        raise StagingError(["cannot empty the staging folder %s: %s" % (staging_dir, shown)])
    manifest, problems = validate_package(zip_path, km, expected, tmp_dir=tmp_dir)
    if problems or manifest is None:
        raise StagingError(problems or ["the package has no manifest"])
    if not in_range(kodi_version, manifest.kodi_min, manifest.kodi_max):
        # U+2013 EN DASH between the two versions
        raise StagingError(["Kodi %s is outside %s\u2013%s" % (kodi_version, manifest.kodi_min, manifest.kodi_max)])
    _unpack(zip_path, fs, staging_dir)
    return manifest


def stage(
    zip_path: str,
    fs: FS,
    staging_dir: str,
    km: KeepMap,
    kodi_version: str,
    expected: Optional[BuildEntry] = None,
    tmp_dir: Optional[str] = None,
) -> Manifest:
    """Validate the package at zip_path and unpack it into staging_dir; returns its manifest.

    staging_dir is emptied first (it is the wizard's own folder, never the Kodi home). The package must pass
    validate_package (against `expected`, the catalog entry, when given) and its Kodi range must contain
    kodi_version; the files are then written through fs, directory entries skipped. tmp_dir is where the
    validation makes its temporary copies of settings databases (default: the system temp folder).

    Every failure, a full disk included, ends with the staging folder removed and a StagingError whose problems
    say why. If the folder itself cannot be removed, the problems also say so.
    """
    if not staging_dir:
        raise ValueError("staging_dir must be given")
    try:
        return _stage(zip_path, fs, staging_dir, km, kodi_version, expected, tmp_dir)
    except Exception as exc:
        left = _discard(fs, staging_dir)
        error = exc
        if not isinstance(exc, StagingError):
            error = StagingError(["staging failed: %s: %s" % (type(exc).__name__, exc)])
        if left:
            error.problems.append("the staging folder %s could not be removed" % staging_dir)
        if error is exc:
            raise
        raise error from exc
    except BaseException:  # an interruption (Ctrl-C, SystemExit) stays what it is, but leaves nothing behind either
        _discard(fs, staging_dir)
        raise
