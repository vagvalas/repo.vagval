"""First start: what a restore (or a build an older wizard installed) leaves to do, run by the wizard's service on the
Kodi start after it closed Kodi. A preset's Phase B is presetrun's; this only offers an interrupted reset's backup.

run_first_start goes:
1. Interrupted apply: applying.json is there, and neither the pending marker the apply writes once it is done
   (applied_at = applying.json's started_at) nor a completed install record written by that apply says it
   finished. The home is half-installed: offer its backup (restore is the caller's, it writes its own markers), or
   say there is none. applying.json is removed either way, so installs are not blocked for good, and so is a waiting
   preset marker, whose saved logins (keep/PRESET_LOGINS) go to the login retry, whatever the answer. One that names
   a finished apply is only a leftover: it is removed, and setup goes on.
2. Nothing pending: retry the logins still waiting (keep/pending_logins.json) and stop.
3. Count the attempt in pending.json before any work, and give up after MAX_ATTEMPTS: Kodi killed mid-way (or a
   tvOS storage purge) runs it again on the next start, but never forever. Giving up moves the marker to
   gave_up.json, which only retry_setup (Maintenance -> Finish setup) runs.
4-8. Binary addons for this platform, enable addons, refresh repositories, switch the skin, retry waiting logins.
9-10. Mark the install record complete, remove a leftover applying.json (setup is not finished while it stays)
   and the marker, show one summary.
When Kodi starts shutting down (checked after the binary addons, and again before step 9), first start stops there:
nothing is recorded, the marker stays and no summary is shown, so the next start runs it again.

Waiting logins are retried once per start and given up after MAX_ATTEMPTS starts, since a store that never appears
would keep them waiting for good. Once nothing waits, or they are given up, every copy of them in the wizard's
folder is removed (pending_logins.json, keep/logins.json and the try count). keep/files.json (the favourites,
sources and advancedsettings saved for the install; sources.xml can hold passwords) is removed whenever the setup
finishes (ready, partial or gave up). An interrupted apply leaves keep/ alone: it may hold the only copy.

Kodi itself is the injected KodiOps; files go through the FS passed in. Pure Python, no Kodi imports.
"""

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from typing import Any, Callable, List, Optional

from .fs import FS
from .installer import KEEP_FILES_JSON, KEEP_LOGINS, hand_preset_logins_to_retry
from .keepmap import KeepMap, restore_logins
from .record import (
    FULL_RESET_ID,
    GAVE_UP_FILE,  # noqa: F401  (record's; still read from here as firstrun.GAVE_UP_FILE)
    LOGIN_ATTEMPTS,  # record's (installer resets it too); still read from here as firstrun.LOGIN_ATTEMPTS
    Applying,
    InstallRecord,
    Pending,
    WizardPaths,
    full_reset_done_path,
    gave_up_path,
    clear_applying,
    clear_pending,
    clear_preset_marker,
    read_applying,
    read_json,
    read_pending,
    read_preset_marker,
    read_record,
    write_json,
    write_pending,
    write_record,
)

MAX_ATTEMPTS = 3
INSTALL_TIMEOUT_S = 120  # how long one binary addon may take to install
BUILT_IN_PLATFORMS = ("tvos", "ios")  # binary addons are part of the Kodi app; nothing can be installed
WIZARD_TITLE = "VAGVAL Wizard"  # the summary title when no build is ready (gave up, interrupted apply)
FULL_RESET_NAME = "FULL reset"  # what ask_restore is given for an interrupted FULL reset (its question names it so)

# User-facing lines. U+2014 EM DASH, U+2192 RIGHTWARDS ARROW.
READY_TITLE = "{name} v{version} ready"
RESTORED_TITLE = "Backup restored"
NOT_IN_APP = "{id} isn't included in this Kodi app"
LINUX_HINT = "{id} isn't available for Linux from Kodi's repo \u2014 install the {pkg} package"
NOT_INSTALLED = "{id} couldn't be installed \u2014 retry from Maintenance"
SKIN_FAILED = "Couldn't switch to skin {skin}"
GAVE_UP = "Setup didn't finish after {n} tries \u2014 open the wizard and choose Maintenance \u2192 Finish setup"
NO_BACKUP = "The last change didn't finish and there's no backup to restore. Open the wizard to try again."


class KodiOps(ABC):
    """What Phase B needs from the running Kodi."""

    platform: str  # "windows", "osx", "linux", "android", "tvos" or "ios"

    @abstractmethod
    def has_addon(self, addon_id: str) -> bool:
        """True when the addon is installed (enabled or not)."""

    @abstractmethod
    def install_addon(self, addon_id: str, timeout_s: int) -> bool:
        """Install the addon from Kodi's repositories; True once it is installed, False when it fails or times out."""

    @abstractmethod
    def is_enabled(self, addon_id: str) -> bool:
        """True when the addon is installed and enabled."""

    @abstractmethod
    def set_enabled(self, addon_id: str, enabled: bool) -> bool:
        """Enable or disable the addon; True when Kodi accepted it."""

    @abstractmethod
    def refresh_repos(self) -> None:
        """Have Kodi re-read its repositories and local addons."""

    @abstractmethod
    def current_skin(self) -> str:
        """The id of the skin in use."""

    @abstractmethod
    def set_skin(self, skin: str) -> bool:
        """Switch to the skin; True when it is the skin in use afterwards."""

    @abstractmethod
    def ask_restore(self, build_name: str) -> bool:
        """The install of build_name did not finish: ask whether to restore the backup made before it."""

    @abstractmethod
    def show_summary(self, title: str, lines: List[str]) -> None:
        """Show the one summary of this start: title, then a line per thing that did not work."""

    def aborting(self) -> bool:
        """True once Kodi is shutting down. This default never says so."""
        return False


class UnfinishedApply(Exception):
    """retry_setup refused: applying.json names an apply that did not finish. Restarting Kodi lets first start offer
    its backup."""


@dataclass
class FirstRunResult:
    status: str  # "ready", "partial" (lines say what did not work), "interrupted", "gave_up" or "aborted" (Kodi
    # shut down during it: nothing recorded, the marker kept for the next start)
    lines: List[str]


def linux_package_name(addon_id: str) -> str:
    """The distro package that has a binary addon on Linux: inputstream.adaptive -> kodi-inputstream-adaptive."""
    return "kodi-" + addon_id.lower().replace(".", "-").replace("_", "-")


# ---- small helpers ---------------------------------------------------------------------------------


def _quietly(action: Callable[[], object]) -> None:
    """A clean-up step whose failure must not stop first start; the next start sees what is left."""
    try:
        action()
    except OSError:
        pass


def _gave_up_paths(paths: WizardPaths) -> WizardPaths:
    """paths with pending pointing at gave_up.json, so the Pending helpers read and write it."""
    return replace(paths, pending=gave_up_path(paths))


def _finished_by(rec: InstallRecord, applying: Applying) -> bool:
    """True when rec is the completed record of the install applying.json names: same build and version, written
    by that apply (apply writes installed_at after applying.json's started_at, in the same format) and set up."""
    same = (rec.build_id, rec.version) == (applying.build_id, applying.version)
    return rec.complete and same and rec.installed_at >= applying.started_at


def _apply_finished(fs: FS, paths: WizardPaths, applying: Optional[Applying]) -> bool:
    """True when applying (what applying.json holds; None when damaged) names an apply that finished, so the file is
    only a leftover: the pending marker carries that apply's token (applied_at == started_at), or the install record
    is that apply's and complete. A damaged applying.json never counts as finished."""
    if applying is None:
        return False
    pending = read_pending(fs, paths)
    if pending is not None and pending.applied_at and pending.applied_at == applying.started_at:
        return True
    marker = read_preset_marker(fs, paths)
    if marker is not None and marker.applied_at and marker.applied_at == applying.started_at:
        return True
    if applying.build_id == FULL_RESET_ID:  # a FULL reset leaves a token with its started_at before it finishes
        token = read_json(fs, full_reset_done_path(paths))
        if token is not None and token.get("started_at") == applying.started_at:
            return True
    rec = read_record(fs, paths)
    return rec is not None and _finished_by(rec, applying)


def _finished_applying(fs: FS, paths: WizardPaths) -> bool:
    """True when applying.json is there and is only the leftover of a finished apply."""
    return fs.exists(paths.applying) and _apply_finished(fs, paths, read_applying(fs, paths))


def _display_name(applying: Applying) -> str:
    """What ask_restore calls the unfinished install: the build id, "Backup" for a restore (installer's naming),
    FULL_RESET_NAME for a FULL reset."""
    if applying.build_id == "backup":
        return "Backup"
    return FULL_RESET_NAME if applying.build_id == FULL_RESET_ID else applying.build_id


# ---- pending logins --------------------------------------------------------------------------------


def _attempts_path(paths: WizardPaths) -> str:
    return os.path.join(paths.keep, LOGIN_ATTEMPTS)


def _read_login_attempts(fs: FS, paths: WizardPaths) -> int:
    doc = read_json(fs, _attempts_path(paths)) or {}
    count = doc.get("attempts")
    return count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0


def _drop_saved_logins(fs: FS, paths: WizardPaths) -> None:
    """Remove every copy of saved logins from the wizard's folder: nothing waits any more, or it was given up."""
    for path in (paths.pending_logins, os.path.join(paths.keep, KEEP_LOGINS), _attempts_path(paths)):
        _quietly(lambda: fs.delete(path))


def _retry_logins(fs: FS, paths: WizardPaths, km: KeepMap) -> None:
    """Apply the logins still waiting for their store; give up after MAX_ATTEMPTS starts.

    The try is counted before it is made, so a start that dies during it counts too.
    """
    if not fs.exists(paths.pending_logins):
        _drop_saved_logins(fs, paths)
        return
    try:
        attempts = _read_login_attempts(fs, paths) + 1
        if attempts <= MAX_ATTEMPTS:
            write_json(fs, _attempts_path(paths), {"attempts": attempts})
    except OSError:  # without a count the tries could go on for good
        attempts = MAX_ATTEMPTS + 1
    if attempts > MAX_ATTEMPTS:
        _drop_saved_logins(fs, paths)
        return
    try:
        saved = read_json(fs, paths.pending_logins)  # None when damaged: nothing usable waits
        waiting = restore_logins(fs, paths.home, saved, km) if saved else {}
    except OSError:
        waiting = None  # could not be read or written this time; the list stays as it is
    if waiting == {} or attempts >= MAX_ATTEMPTS:
        _drop_saved_logins(fs, paths)
    elif waiting is not None:
        _quietly(lambda: write_json(fs, paths.pending_logins, waiting))


def _drop_keep_files(fs: FS, paths: WizardPaths) -> None:
    """The setup is over: the copies of the keep files saved for the install are no longer needed."""
    _quietly(lambda: fs.delete(os.path.join(paths.keep, KEEP_FILES_JSON)))


# ---- the steps -------------------------------------------------------------------------------------


def _interrupted(
    fs: FS, paths: WizardPaths, ops: KodiOps, restore: Callable[[str], Any]
) -> Optional[FirstRunResult]:
    """Step 1. None when no apply was interrupted (a leftover applying.json of a finished apply is removed)."""
    if not fs.exists(paths.applying):
        return None
    applying = read_applying(fs, paths)  # None when damaged: which backup it named is lost
    if _apply_finished(fs, paths, applying):
        # Only removing applying.json failed. Never offer the old backup over a finished apply; setup removes the
        # file again once it is done (and does not finish while it stays).
        try:
            clear_applying(fs, paths)
        except OSError:  # the token stays too: it is what tells the next start this is a leftover
            return None
        _quietly(lambda: fs.delete(full_reset_done_path(paths)))
        return None
    # Any pending marker here is older than the unfinished apply (or damaged): it no longer fits the home. The logins
    # a smart reset saved for its Phase B go to the login retry first, never orphaned (a restore would move them too).
    _quietly(lambda: clear_pending(fs, paths))
    _quietly(lambda: hand_preset_logins_to_retry(fs, paths))
    _quietly(lambda: clear_preset_marker(fs, paths))
    _quietly(lambda: fs.delete(full_reset_done_path(paths)))
    # Removed before restore runs: a restore writes its own applying.json, which must stay if it fails too.
    _quietly(lambda: clear_applying(fs, paths))
    if applying is None or not applying.backup or not fs.exists(applying.backup):
        ops.show_summary(WIZARD_TITLE, [NO_BACKUP])
        return FirstRunResult("interrupted", [NO_BACKUP])
    if ops.ask_restore(_display_name(applying)):
        restore(applying.backup)
    return FirstRunResult("interrupted", [])


def _ensure_enabled(ops: KodiOps, addon_id: str) -> None:
    if not ops.is_enabled(addon_id):
        ops.set_enabled(addon_id, True)


def _binary_addons(ops: KodiOps, pending: Pending, lines: List[str]) -> List[str]:
    """Step 4. Returns the binary addons that could not be installed (and a retry might get)."""
    failed = []  # type: List[str]
    for addon_id in pending.binary_addons:
        if ops.has_addon(addon_id):
            _ensure_enabled(ops, addon_id)
        elif ops.platform in BUILT_IN_PLATFORMS:
            lines.append(NOT_IN_APP.format(id=addon_id))
        elif ops.install_addon(addon_id, INSTALL_TIMEOUT_S):
            _ensure_enabled(ops, addon_id)
        else:
            failed.append(addon_id)
            if ops.platform == "linux":
                lines.append(LINUX_HINT.format(id=addon_id, pkg=linux_package_name(addon_id)))
            else:
                lines.append(NOT_INSTALLED.format(id=addon_id))
    return failed


def _give_up(fs: FS, paths: WizardPaths, km: KeepMap, ops: KodiOps, pending: Pending) -> FirstRunResult:
    """Step 3 past MAX_ATTEMPTS. The marker moves to gave_up.json, so Finish setup still has its skin and binary
    addons; the record keeps the binary addons too."""
    write_pending(fs, _gave_up_paths(paths), pending)
    # A leftover applying.json must go first: raises while it stays, leaving the marker for the next start. That
    # comes before the record is marked incomplete, which would stop the record from telling it is a leftover.
    if _finished_applying(fs, paths):
        clear_applying(fs, paths)
    rec = read_record(fs, paths)
    if rec is not None:
        failed = list(dict.fromkeys(rec.failed_binaries + pending.binary_addons))
        write_record(fs, paths, replace(rec, complete=False, failed_binaries=failed))
    clear_pending(fs, paths)
    _retry_logins(fs, paths, km)
    _drop_keep_files(fs, paths)
    line = GAVE_UP.format(n=MAX_ATTEMPTS)
    ops.show_summary(WIZARD_TITLE, [line])
    return FirstRunResult("gave_up", [line])


def _run(fs: FS, paths: WizardPaths, ops: KodiOps, km: KeepMap, pending: Pending) -> FirstRunResult:
    """Steps 3-10 for the pending marker given (written back with the attempt counted)."""
    pending = replace(pending, attempts=max(pending.attempts, 0) + 1)
    write_pending(fs, paths, pending)  # raises before any work when the attempt cannot be counted
    if pending.attempts > MAX_ATTEMPTS:
        return _give_up(fs, paths, km, ops, pending)
    if pending.attempts == 1:  # a new marker: its install saved logins of its own, so their count starts again
        _quietly(lambda: fs.delete(_attempts_path(paths)))

    lines = []  # type: List[str]
    failed = _binary_addons(ops, pending, lines)
    if ops.aborting():  # an install that failed because Kodi is shutting down is no failure to record
        return FirstRunResult("aborted", lines)
    for addon_id in pending.enable:
        _ensure_enabled(ops, addon_id)
    ops.refresh_repos()
    if pending.skin and ops.current_skin() != pending.skin and not ops.set_skin(pending.skin):
        lines.append(SKIN_FAILED.format(skin=pending.skin))
    _retry_logins(fs, paths, km)
    if ops.aborting():  # neither the record nor the marker changes: the next start runs it again
        return FirstRunResult("aborted", lines)

    leftover = _finished_applying(fs, paths)  # decided before the record changes, which it may read
    rec = read_record(fs, paths)
    if rec is not None:
        write_record(fs, paths, replace(rec, complete=True, failed_binaries=failed))
    if leftover:  # raises while it stays: the marker then stays too, and the attempts bound the reruns
        clear_applying(fs, paths)
        _quietly(lambda: fs.delete(full_reset_done_path(paths)))
    clear_pending(fs, paths)
    _quietly(lambda: fs.delete(_gave_up_paths(paths).pending))
    _drop_keep_files(fs, paths)

    if pending.mode == "restore":
        title = RESTORED_TITLE
    else:
        title = READY_TITLE.format(name=pending.name, version=pending.version)
    ops.show_summary(title, lines)
    return FirstRunResult("partial" if lines else "ready", lines)


# ---- entry points ----------------------------------------------------------------------------------


def run_first_start(
    fs: FS, paths: WizardPaths, ops: KodiOps, km: KeepMap, restore: Callable[[str], Any]
) -> Optional[FirstRunResult]:
    """Finish the install the last Kodi session made (see the module docstring); None when there was none.

    restore(backup_zip) is called when the user wants the backup of an interrupted install back (on a device:
    installer.restore_backup, then close Kodi). Raises OSError when a state file cannot be read, or when the attempt
    cannot be counted (then nothing was done); the next start tries again.
    """
    interrupted = _interrupted(fs, paths, ops, restore)
    if interrupted is not None:
        return interrupted
    pending = read_pending(fs, paths)
    if pending is None:
        _retry_logins(fs, paths, km)
        return None
    return _run(fs, paths, ops, km, pending)


def retry_setup(fs: FS, paths: WizardPaths, ops: KodiOps, km: KeepMap) -> FirstRunResult:
    """Maintenance -> Finish setup when no preset's setup waits (that one is presetrun's): run the first start steps
    again, now.

    The marker run is, in order: pending.json, then gave_up.json, with their attempts reset (they know the skin and
    every binary addon); otherwise one rebuilt from the install record: mode "retry", the current skin (the record
    has none), the binary addons that failed, and the addons the build installed. It is written as pending.json
    before any work, so a Kodi that dies during it finishes on the next start. Raises ValueError when there is none.

    Raises UnfinishedApply, changing nothing, when applying.json names an apply that did not finish (also when it is
    damaged): first start, on the next Kodi start, offers its backup.
    """
    if apply_unfinished(fs, paths):
        raise UnfinishedApply("%s names an install that did not finish: restart Kodi to restore its backup" % (
            paths.applying,
        ))  # fmt: skip
    pending = read_pending(fs, paths)
    if pending is None:
        pending = read_pending(fs, _gave_up_paths(paths))
    if pending is not None:
        pending = replace(pending, attempts=0)
    else:
        rec = read_record(fs, paths)
        if rec is None:
            raise ValueError("no build to finish: %s is missing or unusable" % paths.record)
        pending = Pending(
            build_id=rec.build_id, name=rec.name, version=rec.version, mode="retry", skin=ops.current_skin(),
            binary_addons=list(rec.failed_binaries), enable=list(rec.addons),
        )  # fmt: skip
    return _run(fs, paths, ops, km, pending)


def apply_unfinished(fs: FS, paths: WizardPaths) -> bool:
    """True when applying.json names an apply that did not finish (also when it is damaged): nothing may be set up
    over that home, and first start offers its backup on the next Kodi start. Raises OSError when a state file
    cannot be read."""
    return fs.exists(paths.applying) and not _apply_finished(fs, paths, read_applying(fs, paths))


def setup_unfinished(fs: FS, paths: WizardPaths) -> bool:
    """True when Finish setup has work to do: a pending or given-up marker or a usable preset marker is there (a
    damaged one can never run), or the install record lists binary addons that failed, or it is an incomplete record
    of a build. A preset's record (it has parts) alone is never unfinished: only a marker carries a preset's setup.
    Raises OSError when install.json or the preset marker cannot be read."""
    if fs.exists(paths.pending) or fs.exists(_gave_up_paths(paths).pending):
        return True
    if read_preset_marker(fs, paths) is not None:
        return True
    rec = read_record(fs, paths)
    return rec is not None and (bool(rec.failed_binaries) or (not rec.complete and not rec.parts))
