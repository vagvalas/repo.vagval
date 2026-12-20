"""The installer, run inside the wizard while Kodi is open: Phase A of a preset, the FULL reset, backups, restores
and the way back from a failed change.

start_preset (spec §6.4 Phase A) checks the preset, then:
- "on_top": writes the preset marker (preset_pending.json) and changes nothing else; Phase B runs straight away.
- "smart": free space for the automatic backup -> automatic backup -> save the logins (keep/PRESET_LOGINS) ->
  applying marker and preset marker -> smart removal (reset.smart_remove) -> an older build's unfinished setup is
  forgotten -> the marker records that the removal finished. The caller then closes Kodi; Phase B runs on the next
  start.
full_reset (spec §6.4a) goes: free space for the automatic backup -> automatic backup (labelled "full") -> applying
marker -> FULL removal (reset.full_remove) -> the wizard forgets the build, the preset, first start's work and every
saved login -> the finished token. The caller then closes Kodi.
A reset never runs without its automatic backup. Where the logins survive a reset: those in the home (addon_data)
are in the backup zip; those the wizard keeps outside it (keep/pending_logins.json and keep/PRESET_LOGINS) are in the
backup's logins sidecar (<zip>LOGINS_SUFFIX), which restore_backup hands to keep/pending_logins.json.

A restore goes: check (stage the zip) -> applying marker -> apply (wipe, copy, merge settings, mark addons) ->
pending marker. Until the removal or apply starts, a failure leaves the Kodi home exactly as it was: only the
wizard's own data folder changes (staging and temp folders, the automatic backup). A failure during it is rolled
back from the automatic backup when there is one (_roll_back).

Every outcome is an InstallOutcome. Its reason when ok is False:
- "unfinished_install": applying.json says an earlier change did not finish; detail names its backup (also in
  backup), to be restored first. Nothing is changed. restore_backup still runs: it is the way out.
- "kodi_version" (start_preset): the preset is not for this Kodi.
- "nothing_ticked" (start_preset): none of the preset's parts is ticked. Nothing is changed.
- "no_space" (resets): no room for the automatic backup; detail says how much is needed. Nothing is changed.
- "backup_failed" (resets): the automatic backup could not be made. Nothing is changed and no zip is left.
- "logins_unreadable" (smart reset): a login store cannot be read (locked, cannot be opened, I/O); detail names it.
  The automatic backup just made is kept. A store whose content cannot be used does not stop the reset: the ok
  outcome's detail warns "Logins not saved for: ...".
- "invalid_backup" (restore_backup only): the zip is not a usable backup for this Kodi.
- "save_failed": the saved logins, the preset marker or the applying marker could not be written to the wizard's
  folder. Nothing in the home is changed.
- "apply_failed_restored": the removal or apply failed and the automatic backup was restored.
- "apply_failed": the removal or apply failed and there was no backup, or restoring it failed too. applying.json
  stays, so first start reports the interrupted change and offers the backup again.

Kodi-visible I/O goes through env.fs; the zips (backups) are real paths. No Kodi imports: the UI is the injected
InstallUI.
"""


import dataclasses
import datetime
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional, Tuple

from .apply import ApplyReport, apply_restore
from .download import Opener
from .fs import FS
from .keepmap import KeepMap, SavedLogins, StoreUnreadableError, collect_logins
from .manifest import Manifest
from .package import PackageError, PackageMeta, build_package, estimate_size
from .presets import Preset, part_keys, preset_to_dict, select_parts
from .record import (  # FULL_RESET_ID is record's, also read as installer.FULL_RESET_ID: never a second one
    FULL_RESET_ID,
    LOGIN_ATTEMPTS,
    PRESET_LOGINS,
    Applying,
    InstallRecord,
    Pending,
    PresetMarker,
    WizardPaths,
    clear_applying,
    clear_preset_marker,
    full_reset_done_path,
    gave_up_path,
    read_applying,
    read_json,
    read_record,
    write_applying,
    write_json,
    write_pending,
    write_preset_marker,
    write_record,
)
from .reset import KeepChoice, full_remove, installed_addons, keep_choice_for, smart_keep, smart_remove
from .space import check_space
from .staging import StagingError, stage
from .versions import in_range, kodi_major, kodi_range_for_major

STAGES = ("check", "backup", "reset", "install")
PRESET_MODES = ("on_top", "smart")
NOW_FORMAT = "%Y-%m-%d %H:%M:%S"  # what InstallEnv.now returns (Kodi's own date format in the Addons DB)
KEEP_LOGINS = "logins.json"  # in paths.keep: the logins saved for an install; removed once no longer needed
KEEP_FILES_JSON = "files.json"  # in paths.keep: favourites/sources/advancedsettings saved by an earlier wizard
RECORD_SUFFIX = ".record.json"  # <backup zip> + this: the install record when the backup was made
LOGINS_SUFFIX = ".logins.json"  # <automatic backup zip> + this: the logins the wizard kept outside the home then
# The labels of the automatic backups a reset makes: "auto" (a smart reset), "full" (a FULL reset). Each keeps only its
# newest backup of that label, so a smart reset never removes the way back from before a FULL reset.
AUTO_LABELS = ("auto", "full")

_STAMP_FORMAT = "%Y%m%d-%H%M%S"
_LABEL = re.compile(r"[a-z0-9]+\Z")
_MB = 1024 * 1024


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
    temp: str = ""  # Kodi's temp folder (special://temp), which the resets empty


@dataclass
class InstallOutcome:
    ok: bool
    reason: str = ""  # see the module docstring
    detail: str = ""  # a short cause for the user and the log; when ok, warnings ("" when there are none)
    backup: str = ""  # the backup made (reset) or restored (restore); "" when none
    report: Optional[ApplyReport] = None  # set when the removal or apply ran to its end; report.locked: warnings


# ---- small helpers ---------------------------------------------------------------------------------


def _describe(exc: BaseException) -> str:
    if isinstance(exc, PackageError):
        return str(exc)
    return "%s: %s" % (type(exc).__name__, exc)


def _tmp_dir(paths: WizardPaths) -> str:
    """Where packaging makes its temporary copies (of SQLite files): the system temp folder is not writable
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
    return stage(zip_path, env.fs, env.paths.staging, env.kodi_version)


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


def _preset_logins(paths: WizardPaths) -> str:
    return os.path.join(paths.keep, PRESET_LOGINS)


def _bytes_or_none(fs: FS, path: str) -> Optional[bytes]:
    """The file as it is now, None when there is none: what is put back when a change stops (install.json, for
    _roll_back, and an older preset's marker and saved logins)."""
    return fs.read_bytes(path) if fs.exists(path) else None


def _put_back(fs: FS, path: str, data: Optional[bytes]) -> None:
    """Quietly make the file what _bytes_or_none read: data again, or no file when data is None. A file that already
    holds data is not written again (a step that failed before it got to the file left it as it was)."""
    if data is None:
        _quietly(lambda: fs.delete(path))
        return
    try:
        if _bytes_or_none(fs, path) == data:
            return
    except Exception:
        pass  # cannot tell what it holds now: write it
    _quietly(lambda: fs.write_bytes(path, data))


def _snapshot(fs: FS, paths: List[str]) -> List[Tuple[str, Optional[bytes]]]:
    """(path, _bytes_or_none) for each path: what _put_back_all puts back."""
    return [(path, _bytes_or_none(fs, path)) for path in paths]


def _put_back_all(fs: FS, snapshot: List[Tuple[str, Optional[bytes]]]) -> None:
    for path, data in snapshot:
        _put_back(fs, path, data)


def _forget(fs: FS, paths: List[str]) -> None:
    """Remove each file (nothing there is fine); raises OSError for one that stays."""
    for path in paths:
        if not fs.delete(path):
            raise OSError("cannot remove %s" % path)


def _merge_logins(*docs: Optional[dict]) -> SavedLogins:
    """Login documents (addon id -> {setting id -> value}) merged per addon and setting, a later one winning. None (a
    missing or damaged file) counts as none, and an entry that is not an object is dropped."""
    merged = {}  # type: SavedLogins
    for doc in docs:
        for addon, values in (doc or {}).items():
            if isinstance(values, dict):
                merged.setdefault(addon, {}).update(values)
    return merged


def _kept_logins(fs: FS, paths: WizardPaths) -> SavedLogins:
    """The logins the wizard keeps outside the home now: keep/pending_logins.json, then keep/PRESET_LOGINS winning."""
    return _merge_logins(read_json(fs, paths.pending_logins), read_json(fs, _preset_logins(paths)))


# ---- backups ---------------------------------------------------------------------------------------


def make_backup(env: InstallEnv, label: str) -> str:
    """Back up the Kodi home to backups/<label>-<YYYYmmdd-HHMMSS>.zip and return its path.

    The zip is a package of kind "backup", id "backup", version the timestamp, for the whole Kodi major release
    that is running (so it still restores after a point update). It never holds the wizard's own folder. When an
    install record exists, it is saved next to the zip as <zip>RECORD_SUFFIX, for restore_backup. An automatic backup
    (a label in AUTO_LABELS) also saves the logins the wizard keeps outside the home (_kept_logins; none: no file) as
    <zip>LOGINS_SUFFIX, and then the older backups of the same label are deleted with their sidecars ("auto" never
    deletes a "full" one). Raises PackageError (or another exception) when the backup cannot be made; nothing is
    deleted then, and no zip or sidecar is left.
    """
    if not _LABEL.match(label):
        raise ValueError("a backup label is a plain lowercase word, not %r" % (label,))
    stamp = datetime.datetime.strptime(env.now(), NOW_FORMAT).strftime(_STAMP_FORMAT)
    name = "%s-%s.zip" % (label, stamp)
    zip_path = os.path.join(env.paths.backups, name)
    kodi_min, kodi_max = kodi_range_for_major(kodi_major(env.kodi_version))
    meta = PackageMeta(kind="backup", id="backup", version=stamp, kodi_min=kodi_min, kodi_max=kodi_max, name="Backup")
    record = _read_record_at(env.fs, env.paths, env.paths.record)
    logins = _kept_logins(env.fs, env.paths) if label in AUTO_LABELS else {}
    env.ui.progress("backup", 0)
    try:
        tmp = _make_tmp(env)
    except OSError as exc:
        raise PackageError([str(exc)])
    try:
        build_package(env.fs, env.paths.home, zip_path, meta, env.km, tmp_dir=tmp)
    finally:
        _drop_tmp(env)
    try:
        if record is not None:
            write_record(env.fs, dataclasses.replace(env.paths, record=zip_path + RECORD_SUFFIX), record)
        if logins:
            write_json(env.fs, zip_path + LOGINS_SUFFIX, logins)
    except Exception:
        for path in (zip_path, zip_path + RECORD_SUFFIX, zip_path + LOGINS_SUFFIX):  # the zip and sidecars, or nothing
            _quietly(lambda: env.fs.delete(path))
        raise
    if label in AUTO_LABELS:
        _prune_auto_backups(env, label, name)
    env.ui.progress("backup", 100)
    return zip_path


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _prune_auto_backups(env: InstallEnv, label: str, newest: str) -> None:
    """Delete the <label>-*.zip other than newest, each with its sidecars, but never the one applying.json names:
    until it is restored, it may be the only copy of the setup from before an unfinished install. When applying.json
    is there but cannot be read or parsed, nothing is deleted: it may name any of them."""
    try:
        applying = read_applying(env.fs, env.paths)
    except OSError:
        return
    if applying is None and env.fs.exists(env.paths.applying):
        return
    named = _path_key(applying.backup) if applying is not None and applying.backup else None
    for other in env.fs.listdir(env.paths.backups)[1]:
        if other != newest and other.startswith(label + "-") and other.endswith(".zip"):
            other_path = os.path.join(env.paths.backups, other)
            if _path_key(other_path) != named and env.fs.delete(other_path):
                env.fs.delete(other_path + RECORD_SUFFIX)
                env.fs.delete(other_path + LOGINS_SUFFIX)


BACKUP_NAME = re.compile(r"([a-z0-9]+)-(\d{8}-\d{6})\.zip\Z")  # what make_backup names a backup


class BackupGone(Exception):
    """The name is not a backup in the backups folder (not a plain backup name, or the zip is not there)."""


class BackupInUse(Exception):
    """The backup is the one an unfinished change needs to recover (or applying.json cannot be read to tell)."""


def check_backup_deletable(fs: FS, paths: WizardPaths, name: str) -> None:
    """Raise what delete_backup would refuse backups/<name> with, changing nothing: BackupGone for a name that is not a
    plain backup file name or whose zip is not there, BackupInUse for the backup applying.json names (the recovery
    point of an unfinished reset or restore) or for any backup when applying.json is there but unreadable."""
    if not BACKUP_NAME.match(name):
        raise BackupGone(name)
    zip_path = os.path.join(paths.backups, name)
    if not fs.exists(zip_path) or fs.isdir(zip_path):
        raise BackupGone(name)
    try:
        applying = read_applying(fs, paths)
    except OSError as exc:
        raise BackupInUse("cannot read %s: %s" % (paths.applying, _describe(exc))) from exc
    if applying is None and fs.exists(paths.applying):
        raise BackupInUse("%s is damaged" % paths.applying)
    if applying is not None and applying.backup and _path_key(applying.backup) == _path_key(zip_path):
        raise BackupInUse(name)


def delete_backup(fs: FS, paths: WizardPaths, name: str) -> List[str]:
    """Delete backups/<name> with its sidecars (RECORD_SUFFIX, LOGINS_SUFFIX). Returns the sidecars that could not be
    deleted, for the caller to log (with its zip gone the backup is gone, so that is no failure). Raises what
    check_backup_deletable raises, and OSError when the zip itself cannot be deleted."""
    check_backup_deletable(fs, paths, name)
    zip_path = os.path.join(paths.backups, name)
    if not fs.delete(zip_path):
        raise OSError("cannot delete %s" % zip_path)
    return [zip_path + suffix for suffix in (RECORD_SUFFIX, LOGINS_SUFFIX)
            if fs.exists(zip_path + suffix) and not fs.delete(zip_path + suffix)]  # fmt: skip


def restore_backup(env: InstallEnv, backup_zip: str) -> InstallOutcome:
    """Put the Kodi home back as backup_zip holds it: stage it, then apply it.

    Writes Pending(mode="restore", name="Backup") for first start. The install record saved with the backup (if
    any) becomes install.json again, with complete=False until first start finishes; without one (the backup was
    made with no build installed) install.json is removed, so Home shows no build. No keep data is collected:
    the backup holds the user's own files and logins. The logins saved beside it (<zip>LOGINS_SUFFIX, those the
    wizard kept outside the home) are merged into keep/pending_logins.json, where what waits now wins (it is newer),
    so first start's login retry puts them back. A preset whose Phase B still waits is forgotten (its marker removed,
    the logins its smart reset saved handed to the login retry: hand_preset_logins_to_retry), so Phase B never runs
    over the restored home. applying.json names backup_zip while the restore runs, so an interrupted or failed
    restore is offered again at first start. The backup zip itself is never deleted.
    """
    return _restore_backup(env, backup_zip, saved_logins=True)


def _restore_backup(env: InstallEnv, backup_zip: str, saved_logins: bool) -> InstallOutcome:
    """restore_backup; without saved_logins the logins sidecar and a waiting preset are left alone (_roll_back: the
    change that failed put the wizard's own files back itself)."""
    try:
        return _restore(env, backup_zip, saved_logins)
    finally:
        _quietly(lambda: env.fs.rmtree(env.paths.staging))


def _read_logins_sidecar(fs: FS, backup_zip: str) -> Optional[dict]:
    """The logins saved beside backup_zip; None when there are none or they cannot be read (the restore goes on)."""
    try:
        return read_json(fs, backup_zip + LOGINS_SUFFIX)
    except OSError:
        return None


def _restore(env: InstallEnv, backup_zip: str, saved_logins: bool) -> InstallOutcome:
    fs, paths = env.fs, env.paths
    env.ui.progress("check", 0)
    try:
        manifest = _stage(env, backup_zip)
    except StagingError as exc:
        return InstallOutcome(False, "invalid_backup", "\n".join(exc.problems), backup=backup_zip)
    env.ui.progress("check", 100)
    record = _read_record_at(fs, paths, backup_zip + RECORD_SUFFIX)
    sidecar = _read_logins_sidecar(fs, backup_zip) if saved_logins else None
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
        if _merge_logins(sidecar):
            write_json(fs, paths.pending_logins, _merge_logins(sidecar, read_json(fs, paths.pending_logins)))
        if saved_logins:  # a restore the user chose: a waiting preset no longer fits the home
            hand_preset_logins_to_retry(fs, paths)
            clear_preset_marker(fs, paths)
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
    restored = _restore_backup(env, backup, saved_logins=False)
    if not restored.ok:
        detail += "\nrestoring the backup failed too: %s" % restored.detail
        return InstallOutcome(False, "apply_failed", detail, backup=backup)
    _drop_saved_logins(env)
    if record_bytes is None:
        _quietly(lambda: fs.delete(paths.record))
    else:
        _quietly(lambda: fs.write_bytes(paths.record, record_bytes))
    return InstallOutcome(False, "apply_failed_restored", detail, backup=backup, report=restored.report)


# ---- Phase A of a preset, and the FULL reset --------------------------------------------------------


def _mb_up(n: int) -> int:
    return -(-n // _MB)


def _no_backup_room(env: InstallEnv) -> Optional[InstallOutcome]:
    """The refusal when the automatic backup does not fit, or None: a reset never runs without its backup."""
    free = env.free_bytes()
    need = estimate_size(env.fs, env.paths.home, "backup", env.km)
    if check_space(free, 0, need) == "ok":
        return None
    return InstallOutcome(False, "no_space", "%d MB needed, %d MB free" % (_mb_up(need), free // _MB))


def _auto_backup(env: InstallEnv, label: str = "auto") -> InstallOutcome:
    """Make the automatic backup a reset needs, labelled label (AUTO_LABELS): ok with backup set, or the refusal
    (no_space, backup_failed)."""
    refusal = _no_backup_room(env)
    if refusal is not None:
        return refusal
    try:
        return InstallOutcome(True, backup=make_backup(env, label))
    except Exception as exc:
        return InstallOutcome(False, "backup_failed", _describe(exc))


def _stamp_of(now: str) -> str:
    return datetime.datetime.strptime(now, NOW_FORMAT).strftime(_STAMP_FORMAT)


def _backup_stamp(backup_zip: str) -> str:
    """backups/<label>-<stamp>.zip -> <stamp>, the backup package's version (a label has no "-")."""
    return os.path.splitext(os.path.basename(backup_zip))[0].split("-", 1)[1]


def _save_preset_logins(fs: FS, paths: WizardPaths, saved: SavedLogins) -> None:
    """Write saved to keep/PRESET_LOGINS, merged into what an older smart reset whose Phase B has not finished left
    there: a new value wins for the same addon and setting, and the logins only the older file holds stay (their
    addons are gone from the home, so this collect did not find them). A damaged older file counts as none."""
    write_json(fs, _preset_logins(paths), _merge_logins(read_json(fs, _preset_logins(paths)), saved))


def hand_preset_logins_to_retry(fs: FS, paths: WizardPaths) -> None:
    """The logins a smart reset saved for its Phase B (keep/PRESET_LOGINS) move into keep/pending_logins.json (theirs
    win), where first start's login retry puts them back, instead of staying orphaned: On top and a restore do this to
    a waiting smart reset, Phase B to what it could not restore or when it gives up. Nothing to do when there are none.
    Handing any over starts the login retry's count again (keep/LOGIN_ATTEMPTS, removed quietly), so they get every
    try, as first start does for a new marker. Raises OSError when they cannot be moved."""
    if not fs.exists(_preset_logins(paths)):
        return
    preset = read_json(fs, _preset_logins(paths))
    write_json(fs, paths.pending_logins, _merge_logins(read_json(fs, paths.pending_logins), preset))
    _forget(fs, [_preset_logins(paths)])
    if _merge_logins(preset):
        _quietly(lambda: fs.delete(os.path.join(paths.keep, LOGIN_ATTEMPTS)))


def _smart_reset_state(paths: WizardPaths) -> List[str]:
    """What a smart reset changes in the wizard's folder, put back as it was when the reset stops: the preset marker,
    the saved logins (an older smart reset's, while its Phase B waits) and an older build's given-up setup.
    pending.json is not in it: the restore of a rollback writes its own, and nothing else touches it before."""
    return [paths.preset_marker, _preset_logins(paths), gave_up_path(paths)]


def start_preset(
    env: InstallEnv, preset: Preset, ticked: Iterable[str], mode: str, current_skin: str
) -> InstallOutcome:
    """Phase A of installing preset with the ticked part keys (presets.part_keys), in mode "on_top" or "smart".

    Refused, changing nothing: an unfinished change (unfinished_install), a preset for another Kodi (kodi_version),
    no part of the preset ticked (nothing_ticked; keys the preset does not have are ignored). Raises ValueError for a
    mode not in PRESET_MODES.

    The marker (preset_pending.json) carries what Phase B needs: the preset, its ticked parts in checklist order and
    the preset cut down to them (no network needed later). On top changes nothing in the home (see _on_top): ok with
    no backup, and the caller runs Phase B straight away. Smart reset: see _smart_reset; current_skin is the skin in
    use, kept when the preset's Skin is unticked.
    """
    if mode not in PRESET_MODES:
        raise ValueError("a preset mode is one of %s, not %r" % (", ".join(PRESET_MODES), mode))
    unfinished = _unfinished_install(env)
    if unfinished is not None:
        return unfinished
    if not in_range(env.kodi_version, preset.kodi_min, preset.kodi_max):
        # U+2013 EN DASH between the two versions
        detail = "Kodi %s is outside %s\u2013%s" % (env.kodi_version, preset.kodi_min, preset.kodi_max)
        return InstallOutcome(False, "kodi_version", detail)
    on = set(ticked)
    parts = [key for key in part_keys(preset) if key in on]
    if not parts:
        return InstallOutcome(False, "nothing_ticked")
    marker = PresetMarker(
        preset.id, preset.name, preset.version, mode, parts, preset_to_dict(select_parts(preset, parts))
    )
    if mode == "smart":
        return _smart_reset(env, marker, keep_choice_for(preset, parts, current_skin))
    return _on_top(env, marker)


def _on_top(env: InstallEnv, marker: PresetMarker) -> InstallOutcome:
    """On top, Phase A: the logins a waiting smart reset saved go to the login retry (hand_preset_logins_to_retry),
    then the marker is written over any older one. save_failed puts the wizard's files back as they were."""
    fs, paths = env.fs, env.paths
    try:
        before = _snapshot(fs, [paths.pending_logins, _preset_logins(paths), paths.preset_marker])
    except OSError as exc:
        return InstallOutcome(False, "save_failed", _describe(exc))
    try:
        hand_preset_logins_to_retry(fs, paths)
        write_preset_marker(fs, paths, marker)
    except OSError as exc:
        _put_back_all(fs, before)
        return InstallOutcome(False, "save_failed", _describe(exc))
    return InstallOutcome(True)


def _smart_reset(env: InstallEnv, marker: PresetMarker, keep: KeepChoice) -> InstallOutcome:
    """Smart reset, Phase A (spec §6.4 Phase A 3, §6.4a).

    In order: room for the automatic backup (no_space), the backup (backup_failed), the device's logins
    (logins_unreadable), saved to keep/PRESET_LOGINS for Phase B (_save_preset_logins), then applying.json naming the
    backup and only then the marker (applied_at ""), so a Kodi killed in between leaves an interrupted reset whose
    backup first start offers, never a marker for a home that was not reset (save_failed; install.json and
    _smart_reset_state are read first). Then smart_remove with the keep set worked out from the installed addons and
    keep; an older build's pending.json and gave_up.json are forgotten (Finish setup must not run its steps on the
    reset home); and the marker is written again with applied_at = applying.json's started_at, which tells first
    start the removal finished even when applying.json cannot be removed. Any exception in that step (a marker that
    cannot be rewritten may be damaged, and Phase B could not run) restores the backup. Every failure once the logins
    are being saved removes applying.json (save_failed) or this reset's marker and saved logins, and puts back
    _smart_reset_state as it was.

    ok: backup is the automatic backup, report smart_remove's; detail warns about logins whose store could not be used
    and about an applying.json that could not be removed. The caller closes Kodi; Phase B runs on the next start.
    """
    fs, paths = env.fs, env.paths
    made = _auto_backup(env)
    if not made.ok:
        return made
    backup = made.backup

    skipped = []  # type: List[str]  # login stores whose content cannot be used: a warning once reset
    try:
        saved = collect_logins(fs, paths.home, env.km, skipped=skipped)
    except (StoreUnreadableError, OSError) as exc:
        return InstallOutcome(False, "logins_unreadable", str(exc), backup=backup)
    try:
        record_bytes = _bytes_or_none(fs, paths.record)
        before = _snapshot(fs, _smart_reset_state(paths))
    except OSError as exc:
        return InstallOutcome(False, "save_failed", _describe(exc), backup=backup)
    try:
        _save_preset_logins(fs, paths, saved)
        started_at = env.now()
        write_applying(fs, paths, Applying(marker.preset_id, marker.version, backup, started_at))
        write_preset_marker(fs, paths, marker)
    except OSError as exc:
        _quietly(lambda: clear_applying(fs, paths))  # nothing in the home changed: no reset to finish or restore
        _put_back_all(fs, before)
        return InstallOutcome(False, "save_failed", _describe(exc), backup=backup)

    env.ui.progress("reset", 0)
    try:
        report = smart_remove(fs, paths.home, env.temp, smart_keep(installed_addons(fs, paths.home), keep))
        _forget(fs, [paths.pending, gave_up_path(paths)])
        write_preset_marker(fs, paths, dataclasses.replace(marker, applied_at=started_at))
    except Exception as exc:
        _put_back_all(fs, before)
        return _roll_back(env, backup, record_bytes, exc)

    warnings = []  # type: List[str]
    if skipped:
        warnings.append("Logins not saved for: %s" % "; ".join(skipped))
    warnings.append(_finish(env))
    env.ui.progress("reset", 100)
    return InstallOutcome(True, detail="\n".join(w for w in warnings if w), backup=backup, report=report)


def _forgotten_by_full_reset(paths: WizardPaths) -> List[str]:
    """What the wizard forgets after a FULL reset: the build, the preset and first start's work (a given-up marker
    included: Finish setup would run it on the wiped home), the keep files an earlier wizard saved, and every saved
    login (a FULL reset carries none forward: they would go into addon_data of addons that are gone; the backup's
    logins sidecar holds them)."""
    return [
        paths.record, paths.preset_marker, paths.pending, gave_up_path(paths), paths.pending_logins,
        _preset_logins(paths), _saved_logins(paths), os.path.join(paths.keep, KEEP_FILES_JSON),
    ]  # fmt: skip


def full_reset(env: InstallEnv, backup: bool = True) -> InstallOutcome:
    """FULL reset (spec §6.4a): leave only the wizard, repository.vagval, certifi, the binary addons and the device's
    settings. Installs nothing.

    In order: refused while a change is unfinished (unfinished_install); room for the automatic backup (no_space);
    the backup, labelled "full" (backup_failed; only the next FULL reset prunes it; backup=False skips the space check
    and the backup, and then a failure after the wipe is "apply_failed" without a backup); applying.json with build_id
    FULL_RESET_ID, the backup's stamp as version and the backup (save_failed; install.json and the files in
    _forgotten_by_full_reset are read first). Then full_remove; the
    files in _forgotten_by_full_reset are removed (one that stays raises); the finished token
    (record.full_reset_done_path) is written with applying.json's started_at, which tells first start the reset
    finished even when applying.json cannot be removed. Any exception in that step puts the forgotten files back as
    they were (but pending.json, which the restore writes, and install.json, which _roll_back puts back) and restores
    the backup. Once applying.json is removed the token goes too; when it stays, the token stays for first start.

    ok: backup is the automatic backup, report full_remove's; detail says when applying.json could not be removed.
    The logins in the home are in the backup zip, the ones the wizard kept outside it in its logins sidecar
    (<zip>LOGINS_SUFFIX); restoring the backup hands those to keep/pending_logins.json. The caller closes Kodi.
    """
    fs, paths = env.fs, env.paths
    unfinished = _unfinished_install(env)
    if unfinished is not None:
        return unfinished
    if backup:
        made = _auto_backup(env, "full")
        if not made.ok:
            return made
        backup_zip = made.backup
    else:  # the user chose no new backup: no space check, no backup, and no "full" backup pruned
        backup_zip = ""

    forgotten = _forgotten_by_full_reset(paths)
    try:
        record_bytes = _bytes_or_none(fs, paths.record)
        before = _snapshot(fs, [path for path in forgotten if path not in (paths.record, paths.pending)])
        started_at = env.now()
        stamp = _backup_stamp(backup_zip) if backup_zip else _stamp_of(started_at)
        write_applying(fs, paths, Applying(FULL_RESET_ID, stamp, backup_zip, started_at))
    except OSError as exc:
        _quietly(lambda: clear_applying(fs, paths))  # nothing in the home changed: no reset to finish or restore
        return InstallOutcome(False, "save_failed", _describe(exc), backup=backup_zip)

    env.ui.progress("reset", 0)
    try:
        report = full_remove(fs, paths.home, env.temp)
        _forget(fs, forgotten)
        write_json(fs, full_reset_done_path(paths), {"started_at": started_at})
    except Exception as exc:
        _put_back_all(fs, before)
        return _roll_back(env, backup_zip, record_bytes, exc)

    detail = _finish(env)
    if not detail:  # applying.json is gone, so the token tells nothing any more
        _quietly(lambda: fs.delete(full_reset_done_path(paths)))
    env.ui.progress("reset", 100)
    return InstallOutcome(True, detail=detail, backup=backup_zip, report=report)
