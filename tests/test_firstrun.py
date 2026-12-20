"""run_first_start / retry_setup: Phase B, run by the wizard's service on the Kodi start after an install."""

import dataclasses
import os
import sqlite3
from contextlib import closing

import pytest
from helpers import FEN_SETTINGS_SCHEMA, LockingFS, read

from vagval.core import firstrun
from vagval.core.firstrun import (
    MAX_ATTEMPTS,
    FirstRunResult,
    KodiOps,
    linux_package_name,
    UnfinishedApply,
    retry_setup,
    run_first_start,
    setup_unfinished,
)
from vagval.core.fs import LocalFS
from vagval.core.keepmap import load_keepmap
from vagval.core.record import (
    Applying,
    InstallRecord,
    Pending,
    PresetMarker,
    WizardPaths,
    full_reset_done_path,
    read_applying,
    read_preset_marker,
    write_preset_marker,
    read_json,
    read_pending,
    read_record,
    write_applying,
    write_json,
    write_pending,
    write_record,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))
NOW = "2026-10-20 09:00:00"
SEREN = "userdata/addon_data/plugin.video.seren/settings.xml"
FEN_DB = "userdata/addon_data/plugin.video.fenlight/databases/settings.db"
NO_BACKUP = (
    "The last change didn't finish and there's no backup to restore. Open the wizard to try again."
)
GAVE_UP = "Setup didn't finish after 3 tries — open the wizard and choose Maintenance → Finish setup"

fs = LocalFS()


# ---- fakes -----------------------------------------------------------------------------------------


class KodiKilled(Exception):
    """Stands for Kodi being killed mid-way: nothing after it runs."""


class FakeOps(KodiOps):
    """Kodi as Phase B sees it. present: installed addons; installable: what InstallAddon can get; disabled:
    installed but disabled. Records every call that changes something."""

    def __init__(
        self, platform="windows", present=(), installable=(), disabled=(), skin="skin.estuary", skin_ok=True,
        answer_restore=False, kill_on_install=False,
    ):  # fmt: skip
        self.platform = platform
        self.present = set(present)
        self.installable = set(installable)
        self.disabled = set(disabled)
        self.skin = skin
        self.skin_ok = skin_ok
        self.answer_restore = answer_restore
        self.kill_on_install = kill_on_install
        self.install_calls = []
        self.enabled = []
        self.skin_set = []
        self.asked_restore = []
        self.summaries = []
        self.log = []

    @property
    def summary(self):
        return self.summaries[-1] if self.summaries else None

    def has_addon(self, addon_id):
        return addon_id in self.present

    def install_addon(self, addon_id, timeout_s):
        self.log.append("install")
        self.install_calls.append((addon_id, timeout_s))
        if self.kill_on_install:
            raise KodiKilled(addon_id)
        if addon_id in self.installable:
            self.present.add(addon_id)
            return True
        return False

    def is_enabled(self, addon_id):
        return addon_id not in self.disabled

    def set_enabled(self, addon_id, enabled):
        self.log.append("enable")
        if enabled:
            self.enabled.append(addon_id)
            self.disabled.discard(addon_id)
        return True

    def refresh_repos(self):
        self.log.append("refresh")

    def current_skin(self):
        return self.skin

    def set_skin(self, skin):
        self.log.append("skin")
        self.skin_set.append(skin)
        if self.skin_ok:
            self.skin = skin
        return self.skin_ok

    def ask_restore(self, build_name):
        self.asked_restore.append(build_name)
        return self.answer_restore

    def show_summary(self, title, lines):
        self.log.append("summary")
        self.summaries.append((title, list(lines)))


def no_restore(path):
    raise AssertionError("restore must not be called, got %s" % path)


DEFAULT_PENDING = Pending(
    "main", "VagVal Main", "2.0.0", "fresh", "skin.estuary", ["inputstream.adaptive"], ["plugin.video.seren"]
)


@pytest.fixture
def paths(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    return WizardPaths.from_home(str(home))


def record(**over):
    doc = dict(
        build_id="main", name="VagVal Main", version="2.0.0", kodi_min="21.0.0", kodi_max="21.89.99",
        addons=["plugin.video.seren", "repository.vagval"], installed_at=NOW, complete=False, failed_binaries=[],
    )  # fmt: skip
    doc.update(over)
    return InstallRecord(**doc)


def run(paths, ops, pending_skin=None, **fields):
    """Write the default pending marker (fields and pending_skin override it), then run first start."""
    pending = dataclasses.replace(DEFAULT_PENDING, **fields)
    if pending_skin is not None:
        pending = dataclasses.replace(pending, skin=pending_skin)
    write_pending(fs, paths, pending)
    return run_first_start(fs, paths, ops, KM, no_restore)


def gave_up_path(paths):
    return os.path.join(paths.data, "gave_up.json")


def gave_up_paths(paths):
    """paths with pending pointing at gave_up.json, to read and write it with the Pending helpers."""
    return dataclasses.replace(paths, pending=gave_up_path(paths))


def read_gave_up(paths):
    return read_pending(fs, gave_up_paths(paths))


def backup_zip(paths):
    path = os.path.join(paths.backups, "auto-20261020-090000.zip")
    fs.write_bytes(path, b"PK backup")
    return path


# ---- nothing to do ---------------------------------------------------------------------------------


def test_none_when_nothing_pending(paths):
    ops = FakeOps()
    assert run_first_start(fs, paths, ops, KM, no_restore) is None
    assert ops.log == [] and ops.summaries == []


def test_damaged_pending_marker_reads_as_nothing_pending(paths):
    fs.write_bytes(paths.pending, b"{not json")
    assert run_first_start(fs, paths, FakeOps(), KM, no_restore) is None


# ---- a normal first start --------------------------------------------------------------------------


def test_ready(paths):
    write_record(fs, paths, record())
    write_pending(fs, paths, Pending(
        "main", "VagVal Main", "2.0.0", "fresh", "skin.estuary", ["inputstream.adaptive"], ["plugin.video.seren"]
    ))  # fmt: skip
    ops = FakeOps(platform="windows", installable={"inputstream.adaptive"}, disabled={"plugin.video.seren"})
    r = run_first_start(fs, paths, ops, KM, no_restore)
    assert isinstance(r, FirstRunResult)
    assert r.status == "ready" and r.lines == []
    assert ops.summary == ("VagVal Main v2.0.0 ready", []) and len(ops.summaries) == 1
    assert ops.enabled == ["plugin.video.seren"]
    assert ops.install_calls == [("inputstream.adaptive", 120)]
    assert read_pending(fs, paths) is None
    rec = read_record(fs, paths)
    assert rec.complete and rec.failed_binaries == []


def test_steps_run_in_order(paths):
    ops = FakeOps(platform="windows", disabled={"plugin.video.seren"}, skin="skin.estuary")
    run(paths, ops, pending_skin="skin.arctic.zephyr.2")
    assert ops.log == ["install", "enable", "refresh", "skin", "summary"]


class AbortingOps(FakeOps):
    """FakeOps where Kodi starts shutting down: aborting() answers True from its abort_from-th call on (1-based)."""

    def __init__(self, abort_from, **kwargs):
        super().__init__(**kwargs)
        self.abort_from = abort_from
        self.abort_checks = 0

    def aborting(self):
        self.abort_checks += 1
        return self.abort_checks >= self.abort_from


@pytest.mark.parametrize("abort_from, steps", [
    (1, ["install"]),  # shutting down during the binary addons: nothing after them runs
    (2, ["install", "enable", "refresh", "skin"]),  # shutting down later: still nothing is recorded
])  # fmt: skip
def test_kodi_shutting_down_stops_phase_b_before_anything_is_recorded(paths, abort_from, steps):
    write_record(fs, paths, record())
    ops = AbortingOps(abort_from, disabled={"plugin.video.seren"})
    r = run(paths, ops, pending_skin="skin.arctic.zephyr.2")
    assert r.status == "aborted" and ops.log == steps and ops.summaries == []
    assert read_pending(fs, paths).attempts == 1  # the marker stays: the next start runs Phase B again
    assert read_record(fs, paths).complete is False

    ops = FakeOps(installable={"inputstream.adaptive"})
    again = run_first_start(fs, paths, ops, KM, no_restore)
    assert again.status == "ready" and read_record(fs, paths).complete and read_pending(fs, paths) is None
    assert ops.summary == ("VagVal Main v2.0.0 ready", [])


def test_kodi_ops_are_not_aborting_unless_they_say_so(paths):
    assert FakeOps().aborting() is False  # KodiOps' own answer


def test_present_binary_is_enabled_not_installed(paths):
    ops = FakeOps(present={"inputstream.adaptive"}, disabled={"inputstream.adaptive"})
    r = run(paths, ops)
    assert r.status == "ready" and ops.install_calls == [] and ops.enabled == ["inputstream.adaptive"]


def test_enabled_addons_are_left_alone(paths):
    ops = FakeOps(present={"inputstream.adaptive"})
    run(paths, ops, enable=["plugin.video.seren", "repository.vagval"])
    assert ops.enabled == []


@pytest.mark.parametrize("platform", ["tvos", "ios"])
def test_tvos_never_installs_binaries(paths, platform):
    ops = FakeOps(platform=platform, present=set())
    write_record(fs, paths, record())
    r = run(paths, ops)
    assert ops.install_calls == []
    assert r.status == "partial" and r.lines == ["inputstream.adaptive isn't included in this Kodi app"]
    # no retry can bring it into the app, so it is not offered as one
    assert read_record(fs, paths).failed_binaries == [] and read_record(fs, paths).complete


def test_tvos_checks_built_in_binaries(paths):
    ops = FakeOps(platform="tvos", present={"inputstream.adaptive"})
    r = run(paths, ops)
    assert r.status == "ready" and ops.install_calls == []


def test_linux_hint(paths):
    r = run(paths, FakeOps(platform="linux"))
    assert r.lines == [
        "inputstream.adaptive isn't available for Linux from Kodi's repo — "
        "install the kodi-inputstream-adaptive package"
    ]


@pytest.mark.parametrize(
    "addon_id, package",
    [
        ("inputstream.adaptive", "kodi-inputstream-adaptive"),
        ("inputstream.ffmpegdirect", "kodi-inputstream-ffmpegdirect"),
        ("vfs.rar", "kodi-vfs-rar"),
        ("peripheral.joystick", "kodi-peripheral-joystick"),
    ],
)
def test_linux_package_name(addon_id, package):
    assert linux_package_name(addon_id) == package


def test_linux_install_that_works_needs_no_hint(paths):
    r = run(paths, FakeOps(platform="linux", installable={"inputstream.adaptive"}))
    assert r.status == "ready"


@pytest.mark.parametrize("platform", ["windows", "osx", "android"])
def test_windows_failure_line_and_record(paths, platform):
    write_record(fs, paths, record())
    r = run(paths, FakeOps(platform=platform))
    assert r.status == "partial"
    assert r.lines == ["inputstream.adaptive couldn't be installed — retry from Maintenance"]
    rec = read_record(fs, paths)
    assert rec.failed_binaries == ["inputstream.adaptive"] and rec.complete
    assert read_pending(fs, paths) is None


def test_partial_summary_lists_every_problem(paths):
    ops = FakeOps(platform="windows", skin_ok=False)
    r = run(paths, ops, binary_addons=["inputstream.adaptive", "vfs.rar"], pending_skin="skin.arctic.zephyr.2")
    assert r.lines == [
        "inputstream.adaptive couldn't be installed — retry from Maintenance",
        "vfs.rar couldn't be installed — retry from Maintenance",
        "Couldn't switch to skin skin.arctic.zephyr.2",
    ]
    assert ops.summary == ("VagVal Main v2.0.0 ready", r.lines)


def test_skin_switch_when_kodi_fell_back(paths):
    ops = FakeOps(skin="skin.estuary", present={"inputstream.adaptive"})
    r = run(paths, ops, pending_skin="skin.arctic.zephyr.2")
    assert ops.skin_set == ["skin.arctic.zephyr.2"] and r.status == "ready"


def test_skin_left_alone_when_already_set(paths):
    ops = FakeOps(skin="skin.arctic.zephyr.2", present={"inputstream.adaptive"})
    run(paths, ops, pending_skin="skin.arctic.zephyr.2")
    assert ops.skin_set == []


def test_skin_switch_failure_line(paths):
    ops = FakeOps(skin="skin.estuary", skin_ok=False, present={"inputstream.adaptive"})
    r = run(paths, ops, pending_skin="skin.arctic.zephyr.2")
    assert r.status == "partial" and r.lines == ["Couldn't switch to skin skin.arctic.zephyr.2"]


def test_restore_mode_title(paths):
    ops = FakeOps(present={"inputstream.adaptive"})
    r = run(paths, ops, build_id="backup", name="Backup", version="20261020-090000", mode="restore")
    assert r.status == "ready" and ops.summary == ("Backup restored", [])


def test_no_record_still_finishes(paths):
    r = run(paths, FakeOps(present={"inputstream.adaptive"}))
    assert r.status == "ready" and read_pending(fs, paths) is None and read_record(fs, paths) is None


# ---- attempts --------------------------------------------------------------------------------------


def test_attempt_written_before_work(paths):
    with pytest.raises(KodiKilled):
        run(paths, FakeOps(kill_on_install=True))
    assert read_pending(fs, paths).attempts == 1


def test_gives_up_after_three_attempts(paths):
    write_record(fs, paths, record())
    ops = FakeOps()
    r = run(paths, ops, attempts=3)
    assert r.status == "gave_up" and r.lines == [GAVE_UP]
    assert read_pending(fs, paths) is None
    assert ops.install_calls == [] and ops.skin_set == []
    assert ops.summary == ("VAGVAL Wizard", [GAVE_UP])
    # the binaries are kept in the record, so Finish setup still installs them
    rec = read_record(fs, paths)
    assert not rec.complete and rec.failed_binaries == ["inputstream.adaptive"]
    # and the marker moves to gave_up.json, which the service never runs (R27)
    assert read_gave_up(paths) == dataclasses.replace(DEFAULT_PENDING, attempts=MAX_ATTEMPTS + 1)


def test_never_loops_forever(paths):
    """Kodi killed during every first start: the 4th start gives up and the 5th has nothing to do."""
    write_pending(fs, paths, DEFAULT_PENDING)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        with pytest.raises(KodiKilled):
            run_first_start(fs, paths, FakeOps(kill_on_install=True), KM, no_restore)
        assert read_pending(fs, paths).attempts == attempt
    ops = FakeOps(kill_on_install=True)
    assert run_first_start(fs, paths, ops, KM, no_restore).status == "gave_up"
    assert run_first_start(fs, paths, FakeOps(kill_on_install=True), KM, no_restore) is None


def test_rerun_after_interruption_finishes(paths):
    write_pending(fs, paths, DEFAULT_PENDING)
    with pytest.raises(KodiKilled):
        run_first_start(fs, paths, FakeOps(kill_on_install=True), KM, no_restore)
    r = run_first_start(fs, paths, FakeOps(installable={"inputstream.adaptive"}), KM, no_restore)
    assert r.status == "ready" and read_pending(fs, paths) is None


# ---- interrupted apply (R25) -----------------------------------------------------------------------


def test_interrupted_apply_offers_restore(paths):
    backup_path = backup_zip(paths)
    write_applying(fs, paths, Applying("main", "2.0.0", backup_path, NOW))
    restored = []
    ops = FakeOps(answer_restore=True)
    r = run_first_start(fs, paths, ops, KM, restored.append)
    assert r.status == "interrupted" and restored == [backup_path] and read_applying(fs, paths) is None
    assert ops.asked_restore == ["main"] and ops.summaries == []
    assert not fs.exists(paths.applying)


def test_interrupted_restore_declined_clears_marker(paths):
    backup_path = backup_zip(paths)
    write_applying(fs, paths, Applying("main", "2.0.0", backup_path, NOW))
    ops = FakeOps(answer_restore=False)
    r = run_first_start(fs, paths, ops, KM, no_restore)
    assert r == FirstRunResult("interrupted", [])
    assert ops.asked_restore == ["main"] and not fs.exists(paths.applying)
    assert fs.exists(backup_path)  # still listed in Backup / Restore
    assert run_first_start(fs, paths, FakeOps(), KM, no_restore) is None  # asked once, not on every start


def test_interrupted_restore_of_a_backup_names_it(paths):
    backup_path = backup_zip(paths)
    write_applying(fs, paths, Applying("backup", "20261020-090000", backup_path, NOW))
    ops = FakeOps()
    run_first_start(fs, paths, ops, KM, no_restore)
    assert ops.asked_restore == ["Backup"]


def test_restore_runs_after_the_marker_is_cleared(paths):
    """restore writes its own markers: they are left for the next start (a failed restore is offered again)."""
    backup_path = backup_zip(paths)
    write_applying(fs, paths, Applying("main", "2.0.0", backup_path, NOW))
    seen = []

    def restore(path):
        seen.append(fs.exists(paths.applying))
        write_applying(fs, paths, Applying("backup", "20261020-090000", path, NOW))

    run_first_start(fs, paths, FakeOps(answer_restore=True), KM, restore)
    assert seen == [False]
    assert read_applying(fs, paths).build_id == "backup"


@pytest.mark.parametrize("backup", ["", "missing"])
def test_interrupted_without_backup(paths, backup):
    backup_path = os.path.join(paths.backups, "auto-gone.zip") if backup else ""
    write_applying(fs, paths, Applying("main", "2.0.0", backup_path, NOW))
    ops = FakeOps(answer_restore=True)
    r = run_first_start(fs, paths, ops, KM, no_restore)
    assert r.status == "interrupted" and r.lines == [NO_BACKUP]
    assert ops.asked_restore == [] and ops.summary == ("VAGVAL Wizard", [NO_BACKUP])
    assert not fs.exists(paths.applying)


def test_damaged_applying_marker_is_an_interrupted_apply_without_backup(paths):
    fs.write_bytes(paths.applying, b"garbage")
    ops = FakeOps()
    r = run_first_start(fs, paths, ops, KM, no_restore)
    assert r.status == "interrupted" and r.lines == [NO_BACKUP] and not fs.exists(paths.applying)


def test_leftover_marker_of_a_finished_apply(paths):
    """apply wrote pending.json but Kodi closed before applying.json was removed: the install finished."""
    write_applying(fs, paths, Applying("main", "2.0.0", backup_zip(paths), NOW))
    ops = FakeOps(installable={"inputstream.adaptive"})
    r = run(paths, ops, applied_at=NOW)
    assert r.status == "ready" and ops.asked_restore == [] and not fs.exists(paths.applying)


def test_stale_pending_marker_of_an_older_install(paths):
    """pending.json left by an older install that never finished setup, then a new install was interrupted."""
    write_pending(fs, paths, dataclasses.replace(DEFAULT_PENDING, version="1.0.0", attempts=2))
    backup_path = backup_zip(paths)
    write_applying(fs, paths, Applying("other", "3.0.0", backup_path, NOW))
    ops = FakeOps(answer_restore=False)
    r = run_first_start(fs, paths, ops, KM, no_restore)
    assert r.status == "interrupted" and ops.asked_restore == ["other"] and ops.install_calls == []
    assert not fs.exists(paths.pending) and not fs.exists(paths.applying)


def test_interrupted_reinstall_of_the_same_version(paths):
    """R28/R30: first start of main 2.0.0 was cut short, then a reinstall of main 2.0.0 died mid-apply: the marker
    left carries the token of the earlier apply, not of the one applying.json names."""
    write_record(fs, paths, record(complete=False))
    write_pending(fs, paths, dataclasses.replace(DEFAULT_PENDING, attempts=1, applied_at="2026-10-19 09:00:00"))
    backup_path = backup_zip(paths)
    write_applying(fs, paths, Applying("main", "2.0.0", backup_path, NOW))
    ops = FakeOps(answer_restore=False, installable={"inputstream.adaptive"})
    r = run_first_start(fs, paths, ops, KM, no_restore)
    assert r.status == "interrupted" and ops.asked_restore == ["main"] and ops.install_calls == []
    assert not fs.exists(paths.pending) and not fs.exists(paths.applying)


def test_damaged_applying_marker_with_a_started_pending_marker(paths):
    fs.write_bytes(paths.applying, b"garbage")
    write_pending(fs, paths, dataclasses.replace(DEFAULT_PENDING, attempts=1))
    r = run_first_start(fs, paths, FakeOps(), KM, no_restore)
    assert r.status == "interrupted" and not fs.exists(paths.pending)


def test_leftover_marker_of_a_completed_install(paths):
    """R29a: setup finished, only applying.json stayed: it is removed and no restore is offered."""
    write_record(fs, paths, record(complete=True))
    write_applying(fs, paths, Applying("main", "2.0.0", backup_zip(paths), NOW))
    ops = FakeOps(answer_restore=True)
    assert run_first_start(fs, paths, ops, KM, no_restore) is None
    assert ops.asked_restore == [] and not fs.exists(paths.applying)


def test_same_version_reinstall_over_a_completed_install_is_interrupted(paths):
    """The completed record predates the apply that applying.json names: that apply never wrote its record."""
    write_record(fs, paths, record(complete=True, installed_at="2026-10-19 09:00:00"))
    write_applying(fs, paths, Applying("main", "2.0.0", backup_zip(paths), NOW))
    ops = FakeOps(answer_restore=False)
    assert run_first_start(fs, paths, ops, KM, no_restore).status == "interrupted"
    assert ops.asked_restore == ["main"]


def test_applying_marker_that_cannot_be_removed(paths):
    """R29b: setup does not finish while applying.json stays, and a later start never offers the old backup."""
    locked = LockingFS({"applying.json"})
    write_record(fs, paths, record(complete=False))
    write_pending(fs, paths, dataclasses.replace(DEFAULT_PENDING, applied_at=NOW))
    write_applying(fs, paths, Applying("main", "2.0.0", backup_zip(paths), NOW))
    ops = FakeOps(present={"inputstream.adaptive"}, answer_restore=True)
    with pytest.raises(OSError):
        run_first_start(locked, paths, ops, KM, no_restore)
    assert read_pending(fs, paths).attempts == 1 and read_record(fs, paths).complete and ops.summaries == []
    with pytest.raises(OSError):
        run_first_start(locked, paths, ops, KM, no_restore)
    assert ops.asked_restore == [] and read_pending(fs, paths).attempts == 2
    r = run_first_start(fs, paths, ops, KM, no_restore)
    assert r.status == "ready" and not fs.exists(paths.applying) and not fs.exists(paths.pending)


def test_giving_up_with_an_applying_marker_that_cannot_be_removed(paths):
    locked = LockingFS({"applying.json"})
    write_record(fs, paths, record(complete=True))
    write_pending(fs, paths, dataclasses.replace(DEFAULT_PENDING, attempts=MAX_ATTEMPTS))
    write_applying(fs, paths, Applying("main", "2.0.0", backup_zip(paths), NOW))
    ops = FakeOps(answer_restore=True)
    for _ in range(2):
        with pytest.raises(OSError):
            run_first_start(locked, paths, ops, KM, no_restore)
        assert fs.exists(paths.pending) and ops.asked_restore == [] and ops.summaries == []
    r = run_first_start(fs, paths, ops, KM, no_restore)
    assert r.status == "gave_up" and not fs.exists(paths.applying) and not fs.exists(paths.pending)


def finished_apply_left_its_marker(paths):
    """Phase A applied main 2.0.0 and wrote its pending marker, but could not remove applying.json."""
    write_record(fs, paths, record(complete=False))
    write_pending(fs, paths, dataclasses.replace(DEFAULT_PENDING, applied_at=NOW))
    write_applying(fs, paths, Applying("main", "2.0.0", backup_zip(paths), NOW))


def test_finished_apply_with_a_marker_locked_on_the_first_start(paths):
    """R30, case A: start 1 cannot remove applying.json and dies after counting its attempt; start 2 finishes."""
    finished_apply_left_its_marker(paths)
    ops = FakeOps(kill_on_install=True, answer_restore=True)
    with pytest.raises(KodiKilled):
        run_first_start(LockingFS({"applying.json"}), paths, ops, KM, no_restore)
    assert fs.exists(paths.applying) and read_pending(fs, paths).attempts == 1
    ops = FakeOps(installable={"inputstream.adaptive"}, answer_restore=True)
    r = run_first_start(fs, paths, ops, KM, no_restore)
    assert r.status == "ready" and ops.asked_restore == []
    assert not fs.exists(paths.applying) and not fs.exists(paths.pending) and read_record(fs, paths).complete


def test_finished_apply_with_a_marker_that_stays_locked(paths):
    """R30, case A with a lock that never goes: setup never finishes, but the old backup is never offered."""
    finished_apply_left_its_marker(paths)
    locked = LockingFS({"applying.json"})
    ops = FakeOps(installable={"inputstream.adaptive"}, answer_restore=True)
    for _ in range(MAX_ATTEMPTS + 3):
        with pytest.raises(OSError):
            run_first_start(locked, paths, ops, KM, no_restore)
    assert ops.asked_restore == [] and ops.summaries == [] and fs.exists(paths.pending)


def test_setup_leaves_an_applying_marker_it_did_not_finish(paths):
    """An install started in the wizard while first start ran: its applying.json is not first start's to remove."""
    other = Applying("other", "3.0.0", backup_zip(paths), "2026-10-20 10:00:00")

    class InstallStartsMeanwhile(FakeOps):
        def install_addon(self, addon_id, timeout_s):
            write_applying(fs, paths, other)
            return super().install_addon(addon_id, timeout_s)

    r = run(paths, InstallStartsMeanwhile(installable={"inputstream.adaptive"}), applied_at=NOW)
    assert r.status == "ready" and read_applying(fs, paths) == other


def test_giving_up_leaves_an_applying_marker_it_did_not_finish(paths):
    other = Applying("other", "3.0.0", backup_zip(paths), "2026-10-20 10:00:00")

    class InstallStartsMeanwhile(LocalFS):
        def write_bytes(self, p, data):
            super().write_bytes(p, data)
            if os.path.basename(p) == "gave_up.json":
                write_applying(fs, paths, other)

    write_pending(fs, paths, dataclasses.replace(DEFAULT_PENDING, attempts=MAX_ATTEMPTS))
    r = run_first_start(InstallStartsMeanwhile(), paths, FakeOps(), KM, no_restore)
    assert r.status == "gave_up" and read_applying(fs, paths) == other


def test_retry_setup_refuses_an_unfinished_apply(paths):
    """R30, case B: apply_failed left applying.json on purpose; Finish setup must not hide it."""
    write_record(fs, paths, record(complete=False))
    backup_path = backup_zip(paths)
    write_applying(fs, paths, Applying("main", "2.0.0", backup_path, NOW))
    ops = FakeOps(installable={"inputstream.adaptive"})
    with pytest.raises(UnfinishedApply):
        retry_setup(fs, paths, ops, KM)
    assert ops.log == [] and fs.exists(paths.applying) and not fs.exists(paths.pending)
    assert read_record(fs, paths) == record(complete=False)
    ops = FakeOps(answer_restore=False)
    assert run_first_start(fs, paths, ops, KM, no_restore).status == "interrupted"
    assert ops.asked_restore == ["main"]


def test_retry_setup_refuses_a_damaged_applying_marker(paths):
    write_record(fs, paths, record(complete=True, failed_binaries=["inputstream.adaptive"]))
    fs.write_bytes(paths.applying, b"garbage")
    with pytest.raises(UnfinishedApply):
        retry_setup(fs, paths, FakeOps(), KM)
    assert fs.exists(paths.applying)


def test_retry_setup_clears_a_leftover_applying_marker(paths):
    write_record(fs, paths, record(complete=True, failed_binaries=["inputstream.adaptive"]))
    write_applying(fs, paths, Applying("main", "2.0.0", backup_zip(paths), NOW))
    r = retry_setup(fs, paths, FakeOps(installable={"inputstream.adaptive"}), KM)
    assert r.status == "ready" and not fs.exists(paths.applying)


# ---- retry_setup (R4) ------------------------------------------------------------------------------


def test_retry_setup_uses_record(paths):
    write_record(fs, paths, record(complete=True, failed_binaries=["inputstream.adaptive"]))
    ops = FakeOps(installable={"inputstream.adaptive"}, disabled={"repository.vagval"}, skin="skin.custom")
    r = retry_setup(fs, paths, ops, KM)
    assert r.status == "ready"
    assert ops.install_calls == [("inputstream.adaptive", 120)]
    assert ops.enabled == ["repository.vagval"]
    assert ops.skin_set == []  # the record has no skin: the current one is kept
    assert ops.summary == ("VagVal Main v2.0.0 ready", [])
    rec = read_record(fs, paths)
    assert rec.complete and rec.failed_binaries == []
    assert read_pending(fs, paths) is None


def test_retry_setup_failure_keeps_it_offered(paths):
    write_record(fs, paths, record(complete=True, failed_binaries=["inputstream.adaptive"]))
    r = retry_setup(fs, paths, FakeOps(), KM)
    assert r.status == "partial" and read_record(fs, paths).failed_binaries == ["inputstream.adaptive"]


def test_retry_setup_survives_being_killed(paths):
    write_record(fs, paths, record(failed_binaries=["inputstream.adaptive"]))
    with pytest.raises(KodiKilled):
        retry_setup(fs, paths, FakeOps(kill_on_install=True), KM)
    pending = read_pending(fs, paths)
    assert pending.mode == "retry" and pending.attempts == 1 and pending.binary_addons == ["inputstream.adaptive"]


def test_retry_setup_finishes_a_pending_marker(paths):
    """First start has not finished (or gave up mid-way): the marker knows the skin and every binary addon."""
    write_record(fs, paths, record())
    write_pending(fs, paths, dataclasses.replace(DEFAULT_PENDING, skin="skin.arctic.zephyr.2", attempts=3))
    ops = FakeOps(installable={"inputstream.adaptive"})
    r = retry_setup(fs, paths, ops, KM)
    assert r.status == "ready" and ops.install_calls == [("inputstream.adaptive", 120)]
    assert ops.skin_set == ["skin.arctic.zephyr.2"] and read_record(fs, paths).complete


def test_retry_setup_after_giving_up(paths):
    write_record(fs, paths, record())
    run(paths, FakeOps(), attempts=MAX_ATTEMPTS, pending_skin="skin.arctic.zephyr.2")
    ops = FakeOps(installable={"inputstream.adaptive"}, skin="skin.estuary")
    assert retry_setup(fs, paths, ops, KM).status == "ready"
    assert ops.install_calls == [("inputstream.adaptive", 120)] and read_record(fs, paths).complete
    assert ops.skin_set == ["skin.arctic.zephyr.2"]  # the build's skin, kept in gave_up.json (R27)
    assert not fs.exists(gave_up_path(paths)) and not setup_unfinished(fs, paths)


def test_service_never_runs_a_given_up_marker(paths):
    write_record(fs, paths, record())
    run(paths, FakeOps(), attempts=MAX_ATTEMPTS)
    ops = FakeOps(installable={"inputstream.adaptive"})
    assert run_first_start(fs, paths, ops, KM, no_restore) is None
    assert ops.log == [] and fs.exists(gave_up_path(paths))


def test_retry_setup_prefers_pending_over_gave_up(paths):
    write_pending(fs, paths, dataclasses.replace(DEFAULT_PENDING, skin="skin.from.pending"))
    write_pending(fs, gave_up_paths(paths), dataclasses.replace(DEFAULT_PENDING, skin="skin.from.gave_up"))
    ops = FakeOps(present={"inputstream.adaptive"})
    retry_setup(fs, paths, ops, KM)
    assert ops.skin_set == ["skin.from.pending"]
    assert not fs.exists(gave_up_path(paths))


def test_finished_run_removes_gave_up_marker(paths):
    """A new install's first start finishes: the marker an older install gave up on goes."""
    write_pending(fs, gave_up_paths(paths), dataclasses.replace(DEFAULT_PENDING, version="1.0.0", attempts=4))
    assert run(paths, FakeOps(present={"inputstream.adaptive"})).status == "ready"
    assert not fs.exists(gave_up_path(paths))


@pytest.mark.parametrize(
    "state, unfinished",
    [
        ("nothing", False),
        ("complete", False),
        ("incomplete", True),
        ("failed_binaries", True),
        ("pending", True),
        ("gave_up", True),
    ],
)
def test_setup_unfinished(paths, state, unfinished):
    if state == "complete":
        write_record(fs, paths, record(complete=True))
    elif state == "incomplete":
        write_record(fs, paths, record(complete=False))
    elif state == "failed_binaries":
        write_record(fs, paths, record(complete=True, failed_binaries=["inputstream.adaptive"]))
    elif state == "pending":
        write_record(fs, paths, record(complete=True))
        write_pending(fs, paths, DEFAULT_PENDING)
    elif state == "gave_up":
        write_record(fs, paths, record(complete=True))
        write_pending(fs, gave_up_paths(paths), DEFAULT_PENDING)
    assert setup_unfinished(fs, paths) is unfinished


@pytest.mark.parametrize("complete, failed_binaries, unfinished", [
    (False, [], False), (True, [], False), (True, ["inputstream.adaptive"], True),
])  # fmt: skip
def test_a_presets_record_alone_is_no_unfinished_setup(paths, complete, failed_binaries, unfinished):  # M5
    """A preset's record (it has parts) has nothing for Finish setup to run unless a marker waits; only the binary
    addons a restore's first start could not install (failed_binaries) are still worth a retry."""
    write_record(fs, paths, record(complete=complete, failed_binaries=failed_binaries, parts=["subtitles"]))
    assert setup_unfinished(fs, paths) is unfinished


def test_retry_setup_without_record(paths):
    with pytest.raises(ValueError):
        retry_setup(fs, paths, FakeOps(), KM)


# ---- pending logins (R23) --------------------------------------------------------------------------


def saved_copy(paths):
    return os.path.join(paths.keep, "logins.json")


def counter(paths):
    return os.path.join(paths.keep, firstrun.LOGIN_ATTEMPTS)


def no_credential_copies(paths):
    return not any(fs.exists(p) for p in (paths.pending_logins, saved_copy(paths), counter(paths)))


def fen_db(paths, rows):
    """Fen Light's settings DB in the home; rows maps setting_id -> value."""
    path = os.path.join(paths.home, *FEN_DB.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(FEN_SETTINGS_SCHEMA)
        conn.executemany(
            "INSERT INTO settings VALUES (?, 'string', 'empty_setting', ?)", list(rows.items())
        )
        conn.commit()
    return path


def fen_value(paths, setting_id):
    with closing(sqlite3.connect(os.path.join(paths.home, *FEN_DB.split("/")))) as conn:
        return conn.execute("SELECT setting_value FROM settings WHERE setting_id = ?", (setting_id,)).fetchone()[0]


def waiting_logins(paths, logins):
    write_json(fs, paths.pending_logins, logins)
    write_json(fs, saved_copy(paths), logins)


def test_pending_logins_applied_then_removed(paths):
    waiting_logins(paths, {"plugin.video.seren": {"trakt.auth": "T"}})
    assert run_first_start(fs, paths, FakeOps(), KM, no_restore) is None
    assert b"T</setting>" in read(os.path.join(paths.home, *SEREN.split("/")))
    assert no_credential_copies(paths)


def test_saved_logins_removed_when_nothing_waits(paths):
    write_json(fs, saved_copy(paths), {"plugin.video.seren": {"trakt.auth": "T"}})
    run_first_start(fs, paths, FakeOps(), KM, no_restore)
    assert no_credential_copies(paths)


def test_pending_logins_given_up_after_max_attempts(paths):
    """Fen Light never creates its settings DB: the logins wait 3 starts, then every copy is removed."""
    waiting_logins(paths, {"plugin.video.fenlight": {"rd.token": "abc"}})
    for attempt in range(1, MAX_ATTEMPTS):
        run_first_start(fs, paths, FakeOps(), KM, no_restore)
        assert read_json(fs, paths.pending_logins) == {"plugin.video.fenlight": {"rd.token": "abc"}}
        assert fs.exists(saved_copy(paths))
        assert read_json(fs, counter(paths)) == {"attempts": attempt}
    run_first_start(fs, paths, FakeOps(), KM, no_restore)
    assert no_credential_copies(paths)


def test_pending_logins_applied_once_the_addon_made_its_db(paths):
    waiting_logins(paths, {"plugin.video.fenlight": {"rd.token": "abc"}})
    run_first_start(fs, paths, FakeOps(), KM, no_restore)
    fen_db(paths, {"rd.token": "empty_setting"})
    run_first_start(fs, paths, FakeOps(), KM, no_restore)
    assert fen_value(paths, "rd.token") == "abc"
    assert no_credential_copies(paths)


def test_only_what_still_waits_is_kept(paths):
    fen_db(paths, {"rd.token": "empty_setting"})
    waiting_logins(paths, {"plugin.video.fenlight": {"rd.token": "abc", "trakt.user": "me"}})
    run_first_start(fs, paths, FakeOps(), KM, no_restore)
    assert fen_value(paths, "rd.token") == "abc"
    assert read_json(fs, paths.pending_logins) == {"plugin.video.fenlight": {"trakt.user": "me"}}


def test_a_try_cut_short_counts(paths):
    """Kodi killed during the last try: the next start removes the logins without trying again."""
    waiting_logins(paths, {"plugin.video.seren": {"trakt.auth": "T"}})
    write_json(fs, counter(paths), {"attempts": MAX_ATTEMPTS})
    run_first_start(fs, paths, FakeOps(), KM, no_restore)
    assert not fs.exists(os.path.join(paths.home, *SEREN.split("/")))
    assert no_credential_copies(paths)


def test_damaged_pending_logins_removed(paths):
    fs.write_bytes(paths.pending_logins, b"[1, 2")
    fs.write_bytes(saved_copy(paths), b"{}")
    run_first_start(fs, paths, FakeOps(), KM, no_restore)
    assert no_credential_copies(paths)


def test_logins_retried_during_setup(paths):
    waiting_logins(paths, {"plugin.video.seren": {"trakt.auth": "T"}})
    r = run(paths, FakeOps(present={"inputstream.adaptive"}))
    assert r.status == "ready" and no_credential_copies(paths)


def test_new_install_restarts_the_login_count(paths):
    waiting_logins(paths, {"plugin.video.fenlight": {"rd.token": "abc"}})
    write_json(fs, counter(paths), {"attempts": MAX_ATTEMPTS - 1})
    run(paths, FakeOps(present={"inputstream.adaptive"}))  # the first start of a new install's marker
    assert read_json(fs, counter(paths)) == {"attempts": 1}
    assert fs.exists(paths.pending_logins) and fs.exists(saved_copy(paths))


def test_login_count_restarts_even_when_the_first_start_dies_early(paths):
    waiting_logins(paths, {"plugin.video.fenlight": {"rd.token": "abc"}})
    write_json(fs, counter(paths), {"attempts": MAX_ATTEMPTS - 1})
    with pytest.raises(KodiKilled):
        run(paths, FakeOps(kill_on_install=True))
    run_first_start(fs, paths, FakeOps(present={"inputstream.adaptive"}), KM, no_restore)
    assert read_json(fs, counter(paths)) == {"attempts": 1}


def test_logins_retried_when_giving_up_setup(paths):
    waiting_logins(paths, {"plugin.video.seren": {"trakt.auth": "T"}})
    run(paths, FakeOps(), attempts=MAX_ATTEMPTS)
    assert no_credential_copies(paths)


# ---- keep/files.json (R26) -------------------------------------------------------------------------


def keep_files(paths):
    path = os.path.join(paths.keep, "files.json")
    write_json(fs, path, {"sources": "PHNvdXJjZXMvPg=="})
    return path


@pytest.mark.parametrize("installable, status", [({"inputstream.adaptive"}, "ready"), (set(), "partial")])
def test_keep_files_removed_when_setup_finishes(paths, installable, status):
    path = keep_files(paths)
    assert run(paths, FakeOps(installable=installable)).status == status
    assert not fs.exists(path)


def test_keep_files_removed_when_setup_gives_up(paths):
    path = keep_files(paths)
    assert run(paths, FakeOps(), attempts=MAX_ATTEMPTS).status == "gave_up"
    assert not fs.exists(path)


def test_keep_files_removed_when_retry_setup_finishes(paths):
    write_record(fs, paths, record(failed_binaries=["inputstream.adaptive"]))
    path = keep_files(paths)
    retry_setup(fs, paths, FakeOps(installable={"inputstream.adaptive"}), KM)
    assert not fs.exists(path)


@pytest.mark.parametrize("with_backup", [True, False])
def test_interrupted_apply_leaves_keep_files(paths, with_backup):
    path = keep_files(paths)
    write_applying(fs, paths, Applying("main", "2.0.0", backup_zip(paths) if with_backup else "", NOW))
    assert run_first_start(fs, paths, FakeOps(), KM, no_restore).status == "interrupted"
    assert fs.exists(path)


def test_interrupted_apply_leaves_logins_for_the_next_start(paths):
    """After an interrupted apply the saved logins may be the only copy: the next start deals with them."""
    waiting_logins(paths, {"plugin.video.seren": {"trakt.auth": "T"}})
    write_applying(fs, paths, Applying("main", "2.0.0", "", NOW))
    run_first_start(fs, paths, FakeOps(), KM, no_restore)
    assert fs.exists(paths.pending_logins) and fs.exists(saved_copy(paths))


# ---- presets: a smart reset's marker, the FULL reset's token ----------------------------------------

S = "2026-12-19 10:00:00"


def marker(**over):
    doc = dict(preset_id="confluence-gr", name="Ελληνικό", version="1.0.0", mode="smart", parts=["skin"], preset={})
    doc.update(over)
    return PresetMarker(**doc)


def test_applying_left_by_a_finished_smart_reset_is_a_leftover(paths):
    write_applying(fs, paths, Applying("confluence-gr", "1.0.0", backup_zip(paths), S))
    write_preset_marker(fs, paths, marker(applied_at=S))
    ops = FakeOps()
    restores = []
    assert run_first_start(fs, paths, ops, KM, restores.append) is None
    assert not os.path.exists(paths.applying) and ops.asked_restore == [] and restores == []
    assert read_preset_marker(fs, paths) is not None


def test_smart_reset_interrupted_during_removal_offers_the_backup(paths):
    write_applying(fs, paths, Applying("confluence-gr", "1.0.0", backup_zip(paths), S))
    write_preset_marker(fs, paths, marker(applied_at=""))
    ops = FakeOps()
    run_first_start(fs, paths, ops, KM, no_restore)
    assert ops.asked_restore == ["confluence-gr"] and not os.path.exists(paths.preset_marker)


def test_setup_unfinished_when_a_preset_marker_waits(paths):
    assert not setup_unfinished(fs, paths)
    write_preset_marker(fs, paths, marker())
    assert setup_unfinished(fs, paths)


def test_a_damaged_preset_marker_is_no_unfinished_setup(paths):
    fs.write_bytes(paths.preset_marker, b"{not json")  # nothing can run from it: Home must not offer Finish setup
    assert not setup_unfinished(fs, paths)


PRESET_LOGINS = {"plugin.video.seren": {"trakt.auth": "T"}}


@pytest.mark.parametrize("answer, with_backup", [(False, True), (True, True), (False, False)])
def test_an_interrupted_smart_reset_hands_its_saved_logins_to_the_login_retry(paths, answer, with_backup):
    backup = backup_zip(paths) if with_backup else ""
    write_applying(fs, paths, Applying("confluence-gr", "1.0.0", backup, S))
    write_preset_marker(fs, paths, marker(applied_at=""))
    write_json(fs, os.path.join(paths.keep, "preset_logins.json"), PRESET_LOGINS)
    write_json(fs, paths.pending_logins, {"plugin.video.fen": {"trakt.token": "F"}})
    restored = []
    r = run_first_start(fs, paths, FakeOps(answer_restore=answer), KM, restored.append)
    assert r.status == "interrupted" and restored == ([backup] if answer else [])
    assert read_preset_marker(fs, paths) is None and not os.path.exists(paths.preset_marker)
    assert read_json(fs, paths.pending_logins) == dict(PRESET_LOGINS, **{"plugin.video.fen": {"trakt.token": "F"}})
    assert not os.path.exists(os.path.join(paths.keep, "preset_logins.json"))  # never orphaned


@pytest.mark.parametrize("state, unfinished", [
    ("none", False), ("damaged", True), ("interrupted", True), ("finished_smart_reset", False),
])  # fmt: skip
def test_apply_unfinished(paths, state, unfinished):
    if state == "damaged":
        fs.write_bytes(paths.applying, b"{not json")
    elif state != "none":
        write_applying(fs, paths, Applying("confluence-gr", "1.0.0", "", S))
        write_preset_marker(fs, paths, marker(applied_at=S if state == "finished_smart_reset" else ""))
    assert firstrun.apply_unfinished(fs, paths) is unfinished


def test_interrupted_full_reset_is_named_full_reset(paths):
    write_applying(fs, paths, Applying("full-reset", "20261219-100000", backup_zip(paths), S))
    ops = FakeOps()
    run_first_start(fs, paths, ops, KM, no_restore)
    assert ops.asked_restore == ["FULL reset"] == [firstrun.FULL_RESET_NAME]


def test_finished_full_reset_is_a_leftover_and_first_start_removes_its_token(paths):
    write_applying(fs, paths, Applying("full-reset", "20261219-100000", backup_zip(paths), S))
    write_json(fs, full_reset_done_path(paths), {"started_at": S})
    ops = FakeOps()
    assert run_first_start(fs, paths, ops, KM, no_restore) is None
    assert ops.asked_restore == [] and not os.path.exists(paths.applying)
    assert not os.path.exists(full_reset_done_path(paths))


def test_full_reset_without_its_token_or_with_another_one_is_interrupted(paths):
    write_applying(fs, paths, Applying("full-reset", "20261219-100000", backup_zip(paths), S))
    write_json(fs, full_reset_done_path(paths), {"started_at": "2026-12-18 09:00:00"})
    ops = FakeOps()
    run_first_start(fs, paths, ops, KM, no_restore)
    assert ops.asked_restore == ["FULL reset"] and not os.path.exists(full_reset_done_path(paths))
