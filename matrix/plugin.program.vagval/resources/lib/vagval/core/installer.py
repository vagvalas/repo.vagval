"""The installer: Phase A of an install, run inside the wizard while Kodi is open. Also backups and restores.

install_build goes: Kodi range -> free space -> download -> free space again (for what the zip really unpacks to)
-> stage (check) -> automatic backup -> save keep data -> apply -> pending marker. Until apply starts, a failure leaves the Kodi home exactly as it was: only the wizard's
own data folder changes (download, staging and temp folders, keep data, the automatic backup). A failure during
apply is rolled back from the automatic backup.

Every outcome is an InstallOutcome. Its reason when ok is False:
- "unfinished_install": applying.json says an earlier install did not finish; detail names its backup (also in
  backup), to be restored first. Nothing is changed. restore_backup still runs: it is the way out.
- "kodi_version": the build is not for this Kodi.
- "no_space": not enough free space for the install; detail says how much is needed. Checked before the download
  from the catalog entry, and again after it from the sizes in the zip (the download is then deleted).
- "cancelled": the user cancelled, or declined to go on without a backup.
- "download:<DownloadError reason>" ("download:network", "download:checksum_mismatch", "download:http_404", ...),
  or "download:write_failed" when the zip cannot be written to the wizard's folder.
- "invalid_build": the zip failed the package check, or the wizard's tmp folder cannot be made for it; detail
  holds the problems, one per line.
- "backup_failed": the automatic backup could not be made (also when the wizard's tmp folder cannot be made).
- "logins_unreadable": a login store cannot be read (locked, cannot be opened, I/O); detail names it. Turning off
  Keep logins gets past it. The automatic backup just made is kept (it is the newest copy of this setup). A store
  whose content cannot be used (damaged, or laid out for another version of the addon) does not stop the install:
  the ok outcome's detail warns "Logins not saved for: ...".
- "save_failed": the keep data or the applying marker could not be written to the wizard's folder.
- "apply_failed_restored": apply failed and the automatic backup was restored.
- "apply_failed": apply failed and there was no backup, or restoring it failed too. applying.json stays, so first
  start reports the interrupted install and offers the backup again.
- "invalid_backup" (restore_backup only): the zip is not a usable backup for this Kodi.

Kodi-visible I/O goes through env.fs; the zips (download, backups) are real paths. No Kodi imports: the UI is the
injected InstallUI.
"""

import base64
import dataclasses
import datetime
import os
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from .apply import KEEP_FILES, ApplyReport, KeepOptions, apply_install
from .catalog import BuildEntry
from .download import DownloadError, Opener, download
from .fs import FS
from .keepmap import KeepMap, SavedLogins, StoreUnreadableError, collect_logins
from .manifest import Manifest
from .package import PackageError, PackageMeta, build_package, estimate_size
from .record import (
    Applying,
    InstallRecord,
    Pending,
    WizardPaths,
    clear_applying,
    read_applying,
    read_json,
    read_record,
    write_applying,
    write_json,
    write_pending,
    write_record,
)
from .space import check_space, install_need, unpack_need, unpacked_size
from .staging import StagingError, stage
from .versions import in_range, kodi_major, kodi_range_for_major

STAGES = ("download", "check", "backup", "install")
INSTALL_MODES = ("fresh", "update")
NOW_FORMAT = "%Y-%m-%d %H:%M:%S"  # what InstallEnv.now returns (Kodi's own date format in the Addons DB)
KEEP_LOGINS = "logins.json"  # in paths.keep: the logins saved for an install; removed once no longer needed
KEEP_FILES_JSON = "files.json"  # in paths.keep: KEEP_FILES key -> base64 of the file, saved before the last install
RECORD_SUFFIX = ".record.json"  # <backup zip> + this: the install record when the backup was made
DOWNLOAD_RETRIES = 5  # failed requests in a row; the backoff then covers an outage of about 15 s

_STAMP_FORMAT = "%Y%m%d-%H%M%S"
_LABEL = re.compile(r"[a-z0-9]+\Z")
_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._-]")
_MB = 1024 * 1024


class InstallUI(ABC):
    """What the installer needs from the wizard's UI (on a device, a DialogProgress and a yes/no dialog)."""

    @abstractmethod
    def progress(self, stage: str, percent: int) -> None:
        """stage is one of STAGES; percent is 0-100 within that stage."""

    @abstractmethod
    def cancelled(self) -> bool:
        """True once the user asked to cancel. Honoured until apply starts; after that the install runs to its end."""

    @abstractmethod
    def confirm_without_backup(self, need_mb: int, free_mb: int) -> bool:
        """Ask whether to install without the automatic backup: install and backup need need_mb, free_mb is free."""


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
    sleep: Callable[[float], None] = time.sleep  # the download backoff waits through this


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


def _mb_up(size: int) -> int:
    return -(-size // _MB)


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


def _stage(env: InstallEnv, zip_path: str, expected: Optional[BuildEntry]) -> Manifest:
    try:
        tmp = _make_tmp(env)
    except OSError as exc:
        raise StagingError([str(exc)])
    try:
        return stage(zip_path, env.fs, env.paths.staging, env.km, env.kodi_version, expected=expected, tmp_dir=tmp)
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


def download_path(paths: WizardPaths, entry: BuildEntry) -> str:
    """Where the build zip of entry is downloaded: <id>-<version>.zip in the downloads folder, as one plain file name
    whatever the catalog says."""
    return os.path.join(paths.downloads, _UNSAFE_NAME.sub("_", "%s-%s" % (entry.id, entry.version)) + ".zip")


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
    """Put the Kodi home back as backup_zip holds it: stage it, then apply it in "restore" mode.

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
        manifest = _stage(env, backup_zip, expected=None)
    except StagingError as exc:
        return InstallOutcome(False, "invalid_backup", "\n".join(exc.problems), backup=backup_zip)
    if manifest.kind != "backup":
        detail = "%s is a %s, not a backup" % (backup_zip, manifest.kind)
        return InstallOutcome(False, "invalid_backup", detail, backup=backup_zip)
    env.ui.progress("check", 100)
    record = _read_record_at(fs, paths, backup_zip + RECORD_SUFFIX)
    started_at = env.now()
    try:
        write_applying(fs, paths, Applying(manifest.id, manifest.version, backup_zip, started_at))
    except OSError as exc:
        return InstallOutcome(False, "save_failed", _describe(exc), backup=backup_zip)
    env.ui.progress("install", 0)
    try:
        report = apply_install(fs, paths, manifest, "restore", None, env.km, {}, {}, env.now())
        # Either way, never the record apply_install wrote for the "backup" package.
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


# ---- install ---------------------------------------------------------------------------------------


def install_build(env: InstallEnv, entry: BuildEntry, mode: str, keep: KeepOptions) -> InstallOutcome:
    """Download, check and install the build entry describes ("fresh" or "update"), keeping what keep says.

    See the module docstring for the order and the reasons. On every way out the download, staging and temp
    folders are removed again. Raises ValueError for an unknown mode.
    """
    if mode not in INSTALL_MODES:
        raise ValueError("unknown install mode %r" % (mode,))
    unfinished = _unfinished_install(env)
    if unfinished is not None:
        return unfinished
    zip_path = download_path(env.paths, entry)
    try:
        return _install(env, entry, mode, keep, zip_path)
    finally:
        _quietly(lambda: env.fs.delete(zip_path))
        _quietly(lambda: env.fs.rmtree(env.paths.staging))
        _drop_tmp(env)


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


def _install(env: InstallEnv, entry: BuildEntry, mode: str, keep: KeepOptions, zip_path: str) -> InstallOutcome:
    fs, paths, ui = env.fs, env.paths, env.ui

    # 1. Kodi range
    if not in_range(env.kodi_version, entry.kodi_min, entry.kodi_max):
        # U+2013 EN DASH between the two versions
        detail = "Kodi %s is outside %s\u2013%s" % (env.kodi_version, entry.kodi_min, entry.kodi_max)
        return InstallOutcome(False, "kodi_version", detail)

    # 2. Space: for the install, and for the automatic backup on top of it
    free = env.free_bytes()
    need = install_need(entry.size, entry.min_free_mb)
    backup_need = estimate_size(fs, paths.home, "backup", env.km)
    room = check_space(free, need, backup_need)
    if room == "insufficient":
        return InstallOutcome(False, "no_space", "%d MB needed, %d MB free" % (_mb_up(need), free // _MB))
    with_backup = room == "ok"
    if not with_backup and not ui.confirm_without_backup(_mb_up(need + backup_need), free // _MB):
        return InstallOutcome(False, "cancelled")

    # 3. Download. download() starts dest from empty and deletes it on any failure: no partial file is ever used.
    ui.progress("download", 0)

    def progress(done: int, total: int) -> None:
        ui.progress("download", done * 100 // total if total else 100)

    try:
        fs.makedirs(paths.downloads)
        download(
            entry.url, zip_path, entry.size, entry.sha256, env.opener, progress, ui.cancelled,
            retries=DOWNLOAD_RETRIES, sleep=env.sleep,
        )  # fmt: skip
    except DownloadError as exc:
        return InstallOutcome(False, "download:" + exc.reason, exc.detail)
    except OSError as exc:
        return InstallOutcome(False, "download:write_failed", _describe(exc))

    if ui.cancelled():
        return InstallOutcome(False, "cancelled")

    # 4. Space again, now that the zip says what it unpacks to (a zip it cannot say that of fails the check below)
    unpacked = unpacked_size(zip_path)
    if unpacked is not None:
        free = env.free_bytes()
        need = unpack_need(unpacked)
        room = check_space(free, need, backup_need if with_backup else 0)
        if room == "insufficient":
            return InstallOutcome(False, "no_space", "%d MB needed, %d MB free" % (_mb_up(need), free // _MB))
        if room == "no_backup_room":
            if not ui.confirm_without_backup(_mb_up(need + backup_need), free // _MB):
                return InstallOutcome(False, "cancelled")
            with_backup = False

    # 5. Stage: unpack into the staging folder, checked against the catalog entry
    ui.progress("check", 0)
    try:
        manifest = _stage(env, zip_path, expected=entry)
    except StagingError as exc:
        return InstallOutcome(False, "invalid_build", "\n".join(exc.problems))
    ui.progress("check", 100)
    if ui.cancelled():
        return InstallOutcome(False, "cancelled")

    # 6. Automatic backup
    backup = ""
    if with_backup:
        try:
            backup = make_backup(env, "auto")
        except Exception as exc:
            return InstallOutcome(False, "backup_failed", _describe(exc))
        if ui.cancelled():
            return InstallOutcome(False, "cancelled", backup=backup)

    # 7. Save the keep data
    skipped = []  # type: List[str]  # login stores whose content cannot be used: a warning once installed
    try:
        saved = collect_logins(fs, paths.home, env.km, skipped=skipped) if keep.logins else {}  # type: SavedLogins
    except (StoreUnreadableError, OSError) as exc:
        return InstallOutcome(False, "logins_unreadable", str(exc), backup=backup)
    try:
        keep_files = _read_keep_files(fs, paths.home, keep)
        write_json(fs, _saved_logins(paths), saved)
        encoded = {key: base64.b64encode(data).decode("ascii") for key, data in keep_files.items()}
        write_json(fs, os.path.join(paths.keep, KEEP_FILES_JSON), encoded)
    except OSError as exc:
        _drop_saved_logins(env)
        return InstallOutcome(False, "save_failed", _describe(exc), backup=backup)

    # 8. Apply. install.json is put back as it was if apply fails and the backup is restored.
    try:
        previous = read_record(fs, paths)
        record_bytes = fs.read_bytes(paths.record) if fs.exists(paths.record) else None  # type: Optional[bytes]
        started_at = env.now()
        write_applying(fs, paths, Applying(entry.id, entry.version, backup, started_at))
    except OSError as exc:
        _drop_saved_logins(env)
        return InstallOutcome(False, "save_failed", _describe(exc), backup=backup)
    ui.progress("install", 0)
    try:
        report = apply_install(fs, paths, manifest, mode, previous, env.km, saved, keep_files, env.now())
        # Without its pending marker first start cannot finish the build: that counts as a failed apply too.
        write_pending(fs, paths, Pending(
            build_id=manifest.id, name=entry.name, version=manifest.version, mode=mode, skin=manifest.skin,
            binary_addons=list(manifest.binary_addons), enable=_enable(manifest), applied_at=started_at,
        ))  # fmt: skip
    except Exception as exc:
        return _roll_back(env, backup, record_bytes, exc)

    # 9. Finish. From here on a problem is a warning in detail: the build is installed.
    warnings = []  # type: List[str]
    if skipped:
        warnings.append("Logins not saved for: %s" % "; ".join(skipped))
    try:
        _write_pending_logins(fs, paths, keep, saved, report.pending_logins)
    except OSError as exc:
        warnings.append("cannot save the logins still to restore: %s" % _describe(exc))
    # The saved logins are all applied now; while some wait, first start needs them and removes them itself.
    if not report.pending_logins and not fs.delete(_saved_logins(paths)):
        warnings.append("cannot remove the saved logins %s" % _saved_logins(paths))
    warnings.append(_finish(env))
    ui.progress("install", 100)
    return InstallOutcome(True, detail="\n".join(w for w in warnings if w), backup=backup, report=report)


def _read_keep_files(fs: FS, home: str, keep: KeepOptions) -> Dict[str, bytes]:
    """KEEP_FILES key -> the device's file, for each toggle that is on and each file the device has."""
    found = {}  # type: Dict[str, bytes]
    for key, file_name in KEEP_FILES.items():
        path = os.path.join(home, "userdata", file_name)
        if getattr(keep, key) and fs.exists(path):
            found[key] = fs.read_bytes(path)
    return found


def _write_pending_logins(
    fs: FS, paths: WizardPaths, keep: KeepOptions, saved: SavedLogins, waiting: SavedLogins
) -> None:
    """keep/pending_logins.json: the logins this install could not apply yet. With Keep logins on, it also keeps
    what an earlier install left waiting for an addon whose logins this install did not find on the device."""
    pending = {}  # type: SavedLogins
    if keep.logins:
        earlier = read_json(fs, paths.pending_logins) or {}
        pending = {addon: values for addon, values in earlier.items() if addon not in saved}
    pending.update(waiting)
    if pending:
        write_json(fs, paths.pending_logins, pending)
    elif not fs.delete(paths.pending_logins):
        raise OSError("cannot remove %s" % paths.pending_logins)


def _roll_back(env: InstallEnv, backup: str, record_bytes: Optional[bytes], exc: Exception) -> InstallOutcome:
    """apply failed: restore the automatic backup, if there is one."""
    fs, paths = env.fs, env.paths
    detail = _describe(exc)
    _quietly(lambda: fs.delete(paths.pending))  # whatever happens next, this install is not pending
    # When the home cannot be put back, the saved logins stay: it is half-installed and they may still be needed.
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
