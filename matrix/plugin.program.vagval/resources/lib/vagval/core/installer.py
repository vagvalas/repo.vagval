"""The installer, run inside the wizard while Kodi is open: Phase A of a preset, the FULL reset, backups, restores
and the way back from a failed change.

start_preset (spec §6.4 Phase A) checks the preset, then:
- "on_top": writes the preset marker (preset_pending.json) and changes nothing else; Phase B runs straight away.
- "smart": free space for the automatic backup -> automatic backup -> save the logins (keep/PRESET_LOGINS) -> preset
  marker and applying marker -> smart removal (reset.smart_remove) -> the marker records that the removal finished.
  The caller then closes Kodi; Phase B runs on the next start.
full_reset (spec §6.4a) goes: free space for the automatic backup -> automatic backup -> applying marker -> FULL
removal (reset.full_remove) -> the wizard forgets the build, the preset and every saved login (the backup holds
them) -> the finished token. The caller then closes Kodi.
A reset never runs without its automatic backup.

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
from typing import Callable, Iterable, List, Optional

from .apply import ApplyReport, apply_restore
from .download import Opener
from .fs import FS
from .keepmap import KeepMap, SavedLogins, StoreUnreadableError, collect_logins
from .manifest import Manifest
from .package import PackageError, PackageMeta, build_package, estimate_size
from .presets import Preset, part_keys, preset_to_dict, select_parts
from .record import (  # FULL_RESET_ID is record's, also read as installer.FULL_RESET_ID: never a second one
    FULL_RESET_ID,
    PRESET_LOGINS,
    Applying,
    InstallRecord,
    Pending,
    PresetMarker,
    WizardPaths,
    clear_applying,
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


def _preset_logins(paths: WizardPaths) -> str:
    return os.path.join(paths.keep, PRESET_LOGINS)


def _bytes_or_none(fs: FS, path: str) -> Optional[bytes]:
    """The file as it is now, None when there is none: what is put back when a change stops (install.json, for
    _roll_back, and an older preset's marker and saved logins)."""
    return fs.read_bytes(path) if fs.exists(path) else None


def _put_back(fs: FS, path: str, data: Optional[bytes]) -> None:
    """Quietly make the file what _bytes_or_none read: data again, or no file when data is None."""
    if data is None:
        _quietly(lambda: fs.delete(path))
    else:
        _quietly(lambda: fs.write_bytes(path, data))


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


def _auto_backup(env: InstallEnv) -> InstallOutcome:
    """Make the automatic backup a reset needs: ok with backup set, or the refusal (no_space, backup_failed)."""
    refusal = _no_backup_room(env)
    if refusal is not None:
        return refusal
    try:
        return InstallOutcome(True, backup=make_backup(env, "auto"))
    except Exception as exc:
        return InstallOutcome(False, "backup_failed", _describe(exc))


def _backup_stamp(backup_zip: str) -> str:
    """backups/<label>-<stamp>.zip -> <stamp>, the backup package's version (a label has no "-")."""
    return os.path.splitext(os.path.basename(backup_zip))[0].split("-", 1)[1]


def _save_preset_logins(fs: FS, paths: WizardPaths, saved: SavedLogins) -> None:
    """Write saved to keep/PRESET_LOGINS, merged into what an older smart reset whose Phase B has not finished left
    there: a new value wins for the same addon and setting, and the logins only the older file holds stay (their
    addons are gone from the home, so this collect did not find them). A damaged older file counts as none."""
    older = read_json(fs, _preset_logins(paths)) or {}
    merged = {addon: dict(values) for addon, values in older.items() if isinstance(values, dict)}
    for addon, values in saved.items():
        merged.setdefault(addon, {}).update(values)
    write_json(fs, _preset_logins(paths), merged)


def _put_back_preset_state(env: InstallEnv, marker: Optional[bytes], logins: Optional[bytes]) -> None:
    """A smart reset stopped: its marker and saved logins must not stay, since Phase B would run from them (the
    automatic backup holds the logins). The marker and logins an older preset left are put back as they were."""
    _put_back(env.fs, env.paths.preset_marker, marker)
    _put_back(env.fs, _preset_logins(env.paths), logins)


def start_preset(
    env: InstallEnv, preset: Preset, ticked: Iterable[str], mode: str, current_skin: str
) -> InstallOutcome:
    """Phase A of installing preset with the ticked part keys (presets.part_keys), in mode "on_top" or "smart".

    Refused, changing nothing: an unfinished change (unfinished_install), a preset for another Kodi (kodi_version),
    no part of the preset ticked (nothing_ticked; keys the preset does not have are ignored). Raises ValueError for a
    mode not in PRESET_MODES.

    The marker (preset_pending.json) carries what Phase B needs: the preset, its ticked parts in checklist order and
    the preset cut down to them (no network needed later). On top writes only the marker (an older one is replaced):
    ok with no backup, and the caller runs Phase B straight away. Smart reset: see _smart_reset; current_skin is the
    skin in use, kept when the preset's Skin is unticked.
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
    try:
        write_preset_marker(env.fs, env.paths, marker)
    except OSError as exc:
        return InstallOutcome(False, "save_failed", _describe(exc))
    return InstallOutcome(True)


def _smart_reset(env: InstallEnv, marker: PresetMarker, keep: KeepChoice) -> InstallOutcome:
    """Smart reset, Phase A (spec §6.4 Phase A 3, §6.4a).

    In order: room for the automatic backup (no_space), the backup (backup_failed), the device's logins
    (logins_unreadable), saved to keep/PRESET_LOGINS for Phase B (_save_preset_logins), then the marker (applied_at
    "") and applying.json naming the backup (save_failed; install.json, an older marker and older saved logins are
    read first). Then smart_remove with the keep set worked out from the installed addons and keep, and the marker is
    written again with applied_at = applying.json's started_at, which tells first start the removal finished even
    when applying.json cannot be removed. Any exception in that step (a marker that cannot be rewritten may be
    damaged, and Phase B could not run) restores the backup. Every failure once the logins are being saved removes
    this reset's marker and saved logins, putting back the ones an older preset left (_put_back_preset_state).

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
        older_marker = _bytes_or_none(fs, paths.preset_marker)
        older_logins = _bytes_or_none(fs, _preset_logins(paths))
    except OSError as exc:
        return InstallOutcome(False, "save_failed", _describe(exc), backup=backup)
    try:
        _save_preset_logins(fs, paths, saved)
        started_at = env.now()
        write_preset_marker(fs, paths, marker)
        write_applying(fs, paths, Applying(marker.preset_id, marker.version, backup, started_at))
    except OSError as exc:
        _put_back_preset_state(env, older_marker, older_logins)
        return InstallOutcome(False, "save_failed", _describe(exc), backup=backup)

    env.ui.progress("reset", 0)
    try:
        report = smart_remove(fs, paths.home, env.temp, smart_keep(installed_addons(fs, paths.home), keep))
        write_preset_marker(fs, paths, dataclasses.replace(marker, applied_at=started_at))
    except Exception as exc:
        _put_back_preset_state(env, older_marker, older_logins)
        return _roll_back(env, backup, record_bytes, exc)

    warnings = []  # type: List[str]
    if skipped:
        warnings.append("Logins not saved for: %s" % "; ".join(skipped))
    warnings.append(_finish(env))
    env.ui.progress("reset", 100)
    return InstallOutcome(True, detail="\n".join(w for w in warnings if w), backup=backup, report=report)


def _forgotten_by_full_reset(paths: WizardPaths) -> List[str]:
    """What the wizard forgets after a FULL reset: the build, the preset and first start's work (a given-up marker
    included: Finish setup would run it on the wiped home), and every saved login (a FULL reset carries none forward:
    they would go into addon_data of addons that are gone)."""
    return [
        paths.record, paths.preset_marker, paths.pending, gave_up_path(paths), paths.pending_logins,
        _preset_logins(paths), _saved_logins(paths),
    ]  # fmt: skip


def full_reset(env: InstallEnv) -> InstallOutcome:
    """FULL reset (spec §6.4a): leave only the wizard, repository.vagval, certifi, the binary addons and the device's
    settings. Installs nothing.

    In order: refused while a change is unfinished (unfinished_install); room for the automatic backup (no_space);
    the backup (backup_failed); applying.json with build_id FULL_RESET_ID, the backup's stamp as version and the
    backup (save_failed; install.json is read first, for _roll_back). Then full_remove; the files in
    _forgotten_by_full_reset are removed (one that stays raises); the finished token (record.full_reset_done_path)
    is written with applying.json's started_at, which tells first start the reset finished even when applying.json
    cannot be removed. Any exception in that step restores the backup. Once applying.json is removed the token goes
    too; when it stays, the token stays for first start.

    ok: backup is the automatic backup (it holds every login), report full_remove's; detail says when applying.json
    could not be removed. The caller closes Kodi.
    """
    fs, paths = env.fs, env.paths
    unfinished = _unfinished_install(env)
    if unfinished is not None:
        return unfinished
    made = _auto_backup(env)
    if not made.ok:
        return made
    backup = made.backup

    try:
        record_bytes = _bytes_or_none(fs, paths.record)
        started_at = env.now()
        write_applying(fs, paths, Applying(FULL_RESET_ID, _backup_stamp(backup), backup, started_at))
    except OSError as exc:
        return InstallOutcome(False, "save_failed", _describe(exc), backup=backup)

    env.ui.progress("reset", 0)
    try:
        report = full_remove(fs, paths.home, env.temp)
        for path in _forgotten_by_full_reset(paths):
            if not fs.delete(path):
                raise OSError("cannot remove %s" % path)
        write_json(fs, full_reset_done_path(paths), {"started_at": started_at})
    except Exception as exc:
        return _roll_back(env, backup, record_bytes, exc)

    detail = _finish(env)
    if not detail:  # applying.json is gone, so the token tells nothing any more
        _quietly(lambda: fs.delete(full_reset_done_path(paths)))
    env.ui.progress("reset", 100)
    return InstallOutcome(True, detail=detail, backup=backup, report=report)
