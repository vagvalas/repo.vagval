"""The installer, run inside the wizard while Kodi is open: backups, restores and the way back from a failed change.

A restore goes: check (stage the zip) -> applying marker -> apply (wipe, copy, merge settings, mark addons) ->
pending marker. Until apply starts, a failure leaves the Kodi home exactly as it was: only the wizard's own data
folder changes (staging and temp folders). A failure during apply is rolled back from the automatic backup when
there is one (_roll_back).

Every outcome is an InstallOutcome. Its reason when ok is False:
- "unfinished_install": applying.json says an earlier change did not finish; detail names its backup (also in
  backup), to be restored first. Nothing is changed. restore_backup still runs: it is the way out.
- "invalid_backup" (restore_backup only): the zip is not a usable backup for this Kodi.
- "save_failed": the applying marker could not be written to the wizard's folder.
- "apply_failed_restored": apply failed and the automatic backup was restored.
- "apply_failed": apply failed and there was no backup, or restoring it failed too. applying.json stays, so first
  start reports the interrupted change and offers the backup again.

Kodi-visible I/O goes through env.fs; the zips (backups) are real paths. No Kodi imports: the UI is the injected
InstallUI.
"""


import dataclasses
import datetime
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, List, Optional

from .apply import ApplyReport, apply_restore
from .download import Opener
from .fs import FS
from .keepmap import KeepMap
from .manifest import Manifest
from .package import PackageError, PackageMeta, build_package
from .record import (
    Applying,
    InstallRecord,
    Pending,
    WizardPaths,
    clear_applying,
    read_applying,
    read_record,
    write_applying,
    write_pending,
    write_record,
)
from .staging import StagingError, stage
from .versions import kodi_major, kodi_range_for_major

STAGES = ("check", "backup", "install")
NOW_FORMAT = "%Y-%m-%d %H:%M:%S"  # what InstallEnv.now returns (Kodi's own date format in the Addons DB)
KEEP_LOGINS = "logins.json"  # in paths.keep: the logins saved for an install; removed once no longer needed
KEEP_FILES_JSON = "files.json"  # in paths.keep: favourites/sources/advancedsettings saved by an earlier wizard
RECORD_SUFFIX = ".record.json"  # <backup zip> + this: the install record when the backup was made

_STAMP_FORMAT = "%Y%m%d-%H%M%S"
_LABEL = re.compile(r"[a-z0-9]+\Z")


class InstallUI(ABC):
    """What the installer needs from the wizard's UI (on a device, a DialogProgress and a yes/no dialog)."""

    @abstractmethod
    def progress(self, stage: str, percent: int) -> None:
        """stage is one of STAGES; percent is 0-100 within that stage."""

    @abstractmethod
    def cancelled(self) -> bool:
        """True once the user asked to cancel. Honoured until apply starts; after that the install runs to its end."""


@dataclass
class InstallEnv:
    fs: FS
    paths: WizardPaths
    kodi_version: str  # the internal xbmc.addon version of the running Kodi, e.g. "21.3.0"
    free_bytes: Callable[[], int]  # free space where the Kodi home is
    opener: Opener
    km: KeepMap
    ui: InstallUI
    now: Callable[[], str]  # local time as NOW_FORMAT


@dataclass
class InstallOutcome:
    ok: bool
    reason: str = ""  # see the module docstring
    detail: str = ""  # a short cause for the user and the log; when ok, warnings ("" when there are none)
    backup: str = ""  # the backup made (install) or restored (restore); "" when none
    report: Optional[ApplyReport] = None  # set when apply ran to its end; report.locked entries are warnings


# ---- small helpers ---------------------------------------------------------------------------------


def _describe(exc: BaseException) -> str:
    if isinstance(exc, PackageError):
        return str(exc)
    return "%s: %s" % (type(exc).__name__, exc)


def _tmp_dir(paths: WizardPaths) -> str:
    """Where packaging and the package check make their temporary copies: the system temp folder is not writable
    on every device (Android, tvOS)."""
    return os.path.join(paths.data, "tmp")


def _make_tmp(env: InstallEnv) -> str:
    """Create the tmp folder and return it. There is no fallback to the system temp folder: a backup's copies of
    login databases must stay in the wizard's folder, and Android and tvOS may not let us write there anyway.
    Raises OSError("cannot create <tmp folder>: ...") instead."""
    tmp = _tmp_dir(env.paths)
    try:
        env.fs.makedirs(tmp)
        made = env.fs.isdir(tmp)
    except Exception as exc:
        raise OSError("cannot create %s: %s" % (tmp, _describe(exc)))
    if not made:
        raise OSError("cannot create %s: something that is not a folder is in the way" % tmp)
    return tmp


def _quietly(action: Callable[[], object]) -> None:
    """Run a clean-up step; it never raises, since it runs while an outcome or an error is on its way."""
    try:
        action()
    except Exception:
        pass


def _drop_tmp(env: InstallEnv) -> None:
    _quietly(lambda: env.fs.rmtree(_tmp_dir(env.paths)))


def _stage(env: InstallEnv, zip_path: str) -> Manifest:
    try:
        tmp = _make_tmp(env)
    except OSError as exc:
        raise StagingError([str(exc)])
    try:
        return stage(zip_path, env.fs, env.paths.staging, env.km, env.kodi_version, tmp_dir=tmp)
    finally:
        _drop_tmp(env)


def _enable(manifest: Manifest) -> List[str]:
    """What first start enables: the manifest's addons and repositories, as apply marks them in the Addons DB."""
    return list(dict.fromkeys(manifest.enable + manifest.repositories))


def _finish(env: InstallEnv) -> str:
    """Clear the applying marker once everything is recorded; "" or why it could not be cleared."""
    try:
        clear_applying(env.fs, env.paths)
    except OSError as exc:
        return "cannot remove the applying marker: %s" % _describe(exc)
    return ""


def _read_record_at(fs: FS, paths: WizardPaths, path: str) -> Optional[InstallRecord]:
    """The install record stored at path (install.json or a backup's sidecar); None when unusable or unreadable."""
    try:
        return read_record(fs, dataclasses.replace(paths, record=path))
    except OSError:
        return None


def _saved_logins(paths: WizardPaths) -> str:
    return os.path.join(paths.keep, KEEP_LOGINS)


def _drop_saved_logins(env: InstallEnv) -> None:
    """The plain-text logins saved for this install are no longer needed: the home is as it was, or restored."""
    _quietly(lambda: env.fs.delete(_saved_logins(env.paths)))


# ---- backups ---------------------------------------------------------------------------------------


def make_backup(env: InstallEnv, label: str) -> str:
    """Back up the Kodi home to backups/<label>-<YYYYmmdd-HHMMSS>.zip and return its path.

    The zip is a package of kind "backup", id "backup", version the timestamp, for the whole Kodi major release
    that is running (so it still restores after a point update). When an install record exists, it is saved next to
    the zip as <zip>RECORD_SUFFIX, for restore_backup. After an "auto" backup, the older auto-*.zip are deleted with
    their records. Raises PackageError (or another exception) when the backup cannot be made; nothing is deleted
    then, and no zip is left.
    """
    if not _LABEL.match(label):
        raise ValueError("a backup label is a plain lowercase word, not %r" % (label,))
    stamp = datetime.datetime.strptime(env.now(), NOW_FORMAT).strftime(_STAMP_FORMAT)
    name = "%s-%s.zip" % (label, stamp)
    zip_path = os.path.join(env.paths.backups, name)
    kodi_min, kodi_max = kodi_range_for_major(kodi_major(env.kodi_version))
    meta = PackageMeta(kind="backup", id="backup", version=stamp, kodi_min=kodi_min, kodi_max=kodi_max, name="Backup")
    record = _read_record_at(env.fs, env.paths, env.paths.record)
    env.ui.progress("backup", 0)
    try:
        tmp = _make_tmp(env)
    except OSError as exc:
        raise PackageError([str(exc)])
    try:
        build_package(env.fs, env.paths.home, zip_path, meta, env.km, tmp_dir=tmp)
    finally:
        _drop_tmp(env)
    if record is not None:
        try:
            write_record(env.fs, dataclasses.replace(env.paths, record=zip_path + RECORD_SUFFIX), record)
        except Exception:
            _quietly(lambda: env.fs.delete(zip_path))  # a backup is the zip and its record, or nothing
            raise
    if label == "auto":
        _prune_auto_backups(env, name)
    env.ui.progress("backup", 100)
    return zip_path


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _prune_auto_backups(env: InstallEnv, newest: str) -> None:
    """Delete the auto-*.zip other than newest, each with its record, but never the one applying.json names: until
    it is restored, it may be the only copy of the setup from before an unfinished install. When applying.json is
    there but cannot be read or parsed, nothing is deleted: it may name any of them."""
    try:
        applying = read_applying(env.fs, env.paths)
    except OSError:
        return
    if applying is None and env.fs.exists(env.paths.applying):
        return
    named = _path_key(applying.backup) if applying is not None and applying.backup else None
    for other in env.fs.listdir(env.paths.backups)[1]:
        if other != newest and other.startswith("auto-") and other.endswith(".zip"):
            other_path = os.path.join(env.paths.backups, other)
            if _path_key(other_path) != named and env.fs.delete(other_path):
                env.fs.delete(other_path + RECORD_SUFFIX)


def restore_backup(env: InstallEnv, backup_zip: str) -> InstallOutcome:
    """Put the Kodi home back as backup_zip holds it: stage it, then apply it.

    Writes Pending(mode="restore", name="Backup") for first start. The install record saved with the backup (if
    any) becomes install.json again, with complete=False until first start finishes; without one (the backup was
    made with no build installed) install.json is removed, so Home shows no build. No keep data is collected:
    the backup holds the user's own files and logins. applying.json names backup_zip while the restore runs, so an
    interrupted or failed restore is offered again at first start. The backup zip itself is never deleted.
    """
    try:
        return _restore(env, backup_zip)
    finally:
        _quietly(lambda: env.fs.rmtree(env.paths.staging))


def _restore(env: InstallEnv, backup_zip: str) -> InstallOutcome:
    fs, paths = env.fs, env.paths
    env.ui.progress("check", 0)
    try:
        manifest = _stage(env, backup_zip)
    except StagingError as exc:
        return InstallOutcome(False, "invalid_backup", "\n".join(exc.problems), backup=backup_zip)
    env.ui.progress("check", 100)
    record = _read_record_at(fs, paths, backup_zip + RECORD_SUFFIX)
    started_at = env.now()
    try:
        write_applying(fs, paths, Applying(manifest.id, manifest.version, backup_zip, started_at))
    except OSError as exc:
        return InstallOutcome(False, "save_failed", _describe(exc), backup=backup_zip)
    env.ui.progress("install", 0)
    try:
        report = apply_restore(fs, paths, manifest, env.now())
        if record is not None:
            write_record(fs, paths, dataclasses.replace(record, complete=False))
        elif not fs.delete(paths.record):
            raise OSError("cannot remove %s" % paths.record)
        write_pending(fs, paths, Pending(
            build_id=manifest.id, name="Backup", version=manifest.version, mode="restore", skin=manifest.skin,
            binary_addons=list(manifest.binary_addons), enable=_enable(manifest), applied_at=started_at,
        ))  # fmt: skip
    except Exception as exc:
        return InstallOutcome(False, "apply_failed", _describe(exc), backup=backup_zip)
    detail = _finish(env)
    env.ui.progress("install", 100)
    return InstallOutcome(True, detail=detail, backup=backup_zip, report=report)


# ---- unfinished installs and rollback ---------------------------------------------------------------


def _unfinished_install(env: InstallEnv) -> Optional[InstallOutcome]:
    """The refusal to start while applying.json says an earlier install did not finish, or None to go ahead.

    A new install would make a new automatic backup of the half-installed home and write its own applying.json,
    losing the way back to the setup from before. A damaged applying.json reads as none, as every state file does.
    """
    try:
        applying = read_applying(env.fs, env.paths)
    except OSError as exc:
        return InstallOutcome(False, "unfinished_install", "cannot read %s: %s" % (env.paths.applying, _describe(exc)))
    if applying is None:
        return None
    what = "an install of %s %s did not finish" % (applying.build_id, applying.version)
    if applying.backup:
        detail = "%s: restore the backup %s first" % (what, applying.backup)
    else:
        detail = "%s, and it made no backup" % what
    return InstallOutcome(False, "unfinished_install", detail, backup=applying.backup)


def _roll_back(env: InstallEnv, backup: str, record_bytes: Optional[bytes], exc: Exception) -> InstallOutcome:
    """apply failed: restore the automatic backup, if there is one."""
    fs, paths = env.fs, env.paths
    detail = _describe(exc)
    _quietly(lambda: fs.delete(paths.pending))  # whatever happens next, this install is not pending
    # When the home cannot be put back, the saved logins stay: it is half-restored and they may still be needed.
    if not backup:
        return InstallOutcome(False, "apply_failed", detail)
    restored = restore_backup(env, backup)
    if not restored.ok:
        detail += "\nrestoring the backup failed too: %s" % restored.detail
        return InstallOutcome(False, "apply_failed", detail, backup=backup)
    _drop_saved_logins(env)
    if record_bytes is None:
        _quietly(lambda: fs.delete(paths.record))
    else:
        _quietly(lambda: fs.write_bytes(paths.record, record_bytes))
    return InstallOutcome(False, "apply_failed_restored", detail, backup=backup, report=restored.report)
