"""Phase A of a preset (start_preset: On top, Smart reset) and the FULL reset: always behind an automatic backup."""

import os
from glob import glob

import pytest
from helpers import Clock, FailingFS, FakeUI, LockingFS, make_reset_home, preset_dict, read

from vagval.core import firstrun, installer, record
from vagval.core.fs import LocalFS
from vagval.core.installer import InstallEnv, full_reset, restore_backup, start_preset
from vagval.core.keepmap import StoreUnreadableError, load_keepmap
from vagval.core.presets import part_keys, preset_from_dict, select_parts
from vagval.core.record import (
    PRESET_LOGINS,
    Applying,
    InstallRecord,
    Pending,
    PresetMarker,
    WizardPaths,
    full_reset_done_path,
    gave_up_path,
    read_applying,
    read_json,
    read_pending,
    read_preset_marker,
    read_record,
    write_applying,
    write_json,
    write_pending,
    write_preset_marker,
    write_record,
)
from vagval.core.reset import ApplyReport

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))
p = preset_from_dict(preset_dict())
ALL_BUT_ALIVEGR = set(part_keys(p)) - {"addon:plugin.video.alivegr"}
RECORD = InstallRecord("confluence-gr", "Confluence GR", "0.9.0", "21.0.0", "21.89.99", ["plugin.video.umbrella"],
                       "2026-10-01 09:00:00", complete=True)  # fmt: skip
OLDER_BACKUP = "auto-20200101-000000.zip"
OLDER_MARKER = PresetMarker("other", "Other", "2.0.0", "smart", ["skin"], {})  # an earlier preset's Phase B waits
OLDER_LOGINS = {
    "plugin.video.seren": {"trakt.auth": "OLD", "rd.auth": "R"}, "plugin.video.realdebrid": {"access_token": "A"},
}  # fmt: skip
OLD_BUILD = Pending(
    "main", "Main", "2.0.0", "fresh", "skin.arctic.zephyr.2", ["inputstream.adaptive"], ["plugin.video.seren"]
)  # an older build's first start


class KodiDied(BaseException):
    """Kodi was killed: nothing after this runs."""


class DiesAtTheMarker(LocalFS):
    """Kodi is killed while the preset marker is being written."""

    def write_bytes(self, p, data):
        if os.path.basename(p) == "preset_pending.json":
            raise KodiDied()
        super().write_bytes(p, data)


def no_network(url, headers):
    raise AssertionError("Phase A made a request: %s" % url)


@pytest.fixture
def env(tmp_path):
    home, temp = make_reset_home(tmp_path / "k")
    return InstallEnv(
        fs=LocalFS(), paths=WizardPaths.from_home(home), kodi_version="21.3.0", free_bytes=lambda: 10 * 1024 ** 3,
        opener=no_network, km=KM, ui=FakeUI(), now=Clock(), temp=temp,
    )  # fmt: skip


def snapshot(home):
    """(relative path, bytes) of every file in home outside the wizard's own data folder, sorted."""
    wizard = os.path.join(home, "userdata", "addon_data", "plugin.program.vagval")
    found = []
    for root, _dirs, files in os.walk(home):
        if root == wizard or root.startswith(wizard + os.sep):
            continue
        for name in files:
            found.append((os.path.relpath(os.path.join(root, name), home), read(os.path.join(root, name))))
    return sorted(found)


def addon(env, addon_id):
    return os.path.isdir(os.path.join(env.paths.home, "addons", addon_id))


def preset_logins(env):
    return os.path.join(env.paths.keep, PRESET_LOGINS)


def keep_logins(env):
    return os.path.join(env.paths.keep, installer.KEEP_LOGINS)


def keep_files(env):
    return os.path.join(env.paths.keep, installer.KEEP_FILES_JSON)


def older_build(env):
    """An older build whose first start has not finished: its pending marker, and a marker it gave up on."""
    write_pending(env.fs, env.paths, OLD_BUILD)
    write_json(env.fs, gave_up_path(env.paths), {"build_id": "main", "attempts": 4})


def backups(env):
    return sorted(os.path.basename(b) for b in glob(os.path.join(env.paths.backups, "*.zip")))


def older_backup(env):
    """An automatic backup from an earlier change."""
    LocalFS().write_bytes(os.path.join(env.paths.backups, OLDER_BACKUP), b"PK older backup")


def smart(env):
    return start_preset(env, p, ALL_BUT_ALIVEGR, "smart", "skin.confluence")


def assert_untouched_after_backup(env, out, marker=None, logins=None):
    """A reset that stopped before removing: the home is as it was and the backup made for it stays. The preset marker
    is marker and keep/preset_logins.json holds the bytes logins (None: not there), as an older preset left them."""
    assert not out.ok and out.backup and os.path.exists(out.backup)
    assert addon(env, "plugin.video.umbrella") and addon(env, "skin.confluence")
    assert_older_preset_state(env, marker, logins)
    assert not os.path.exists(env.paths.applying)


def assert_older_preset_state(env, marker, logins):
    assert read_preset_marker(env.fs, env.paths) == marker
    assert (read(preset_logins(env)) if os.path.exists(preset_logins(env)) else None) == logins


def older_preset(env):
    """An earlier smart reset whose Phase B has not finished: its marker, and logins only its saved file holds.
    Returns the bytes of that file."""
    write_preset_marker(env.fs, env.paths, OLDER_MARKER)
    write_json(env.fs, preset_logins(env), OLDER_LOGINS)
    return read(preset_logins(env))


# ---- the constants --------------------------------------------------------------------------------


def test_modes_stages_and_the_one_full_reset_id():
    assert installer.PRESET_MODES == ("on_top", "smart")
    assert installer.STAGES == ("check", "backup", "reset", "install")
    assert installer.FULL_RESET_ID is record.FULL_RESET_ID == "full-reset"


def test_the_given_up_marker_is_named_once_in_record(env):
    assert firstrun.GAVE_UP_FILE is record.GAVE_UP_FILE == "gave_up.json"
    assert gave_up_path(env.paths) == os.path.join(env.paths.data, "gave_up.json")


# ---- refusals -------------------------------------------------------------------------------------


def test_unknown_mode_raises(env):
    with pytest.raises(ValueError):
        start_preset(env, p, {"skin"}, "fresh", "")


def test_nothing_ticked_changes_nothing(env):
    before = snapshot(env.paths.home)
    out = start_preset(env, p, {"nonsense"}, "smart", "")
    assert (out.ok, out.reason) == (False, "nothing_ticked")
    assert snapshot(env.paths.home) == before and read_preset_marker(env.fs, env.paths) is None and backups(env) == []


def test_wrong_kodi_is_refused(env):
    env.kodi_version = "20.2.0"
    out = start_preset(env, p, {"skin"}, "on_top", "")
    assert out.reason == "kodi_version" and out.detail == "Kodi 20.2.0 is outside 21.0.0\u201321.89.99"
    assert read_preset_marker(env.fs, env.paths) is None


@pytest.mark.parametrize("mode", ["on_top", "smart"])
def test_unfinished_install_is_refused(env, mode):
    write_applying(env.fs, env.paths, Applying("x", "1", "", "2026-12-19 09:00:00"))
    assert start_preset(env, p, {"skin"}, mode, "").reason == "unfinished_install"
    assert read_preset_marker(env.fs, env.paths) is None and backups(env) == []


# ---- On top ---------------------------------------------------------------------------------------


def test_on_top_writes_the_marker_and_changes_nothing_else(env):
    before = snapshot(env.paths.home)
    out = start_preset(env, p, {"subtitles"}, "on_top", "skin.confluence")
    m = read_preset_marker(env.fs, env.paths)
    assert out.ok and out.backup == "" and (m.mode, m.parts, m.applied_at) == ("on_top", ["subtitles"], "")
    assert (m.preset_id, m.name, m.version) == ("confluence-gr", "Confluence GR", "1.0.0")
    assert preset_from_dict(m.preset) == select_parts(p, {"subtitles"}) and snapshot(env.paths.home) == before
    assert backups(env) == [] and not os.path.exists(env.paths.applying)


def test_on_top_lists_the_ticked_parts_in_checklist_order(env):
    start_preset(env, p, ["kodi_settings", "addon:plugin.video.umbrella", "skin", "nonsense"], "on_top", "")
    assert read_preset_marker(env.fs, env.paths).parts == ["addon:plugin.video.umbrella", "skin", "kodi_settings"]


def test_on_top_replaces_an_older_marker(env):
    write_preset_marker(env.fs, env.paths, PresetMarker("other", "Other", "2.0.0", "smart", ["skin"], {}))
    assert start_preset(env, p, {"skin"}, "on_top", "").ok
    m = read_preset_marker(env.fs, env.paths)
    assert (m.preset_id, m.mode, m.parts) == ("confluence-gr", "on_top", ["skin"])
    assert not os.path.exists(env.paths.pending_logins)  # there were no saved logins to hand over


def test_on_top_over_a_waiting_smart_reset_hands_its_logins_to_the_login_retry(env):
    older_preset(env)
    write_json(env.fs, env.paths.pending_logins, {"plugin.video.seren": {"trakt.auth": "P", "trakt.username": "U"}})
    assert start_preset(env, p, {"skin"}, "on_top", "").ok
    assert read_json(env.fs, env.paths.pending_logins) == {
        "plugin.video.seren": {"trakt.auth": "OLD", "rd.auth": "R", "trakt.username": "U"},  # the smart reset's win
        "plugin.video.realdebrid": {"access_token": "A"},
    }
    assert not os.path.exists(preset_logins(env)) and read_preset_marker(env.fs, env.paths).mode == "on_top"


@pytest.mark.parametrize("after", [None, "pending_logins.json"])  # the logins cannot move; the marker cannot be written
def test_on_top_that_cannot_save_changes_nothing(env, after):
    logins = older_preset(env)
    env.fs = FailingFS(1, after_path_suffix=after)
    out = start_preset(env, p, {"skin"}, "on_top", "")
    assert (out.ok, out.reason) == (False, "save_failed")
    assert_older_preset_state(env, OLDER_MARKER, logins)
    assert not os.path.exists(env.paths.pending_logins)


def test_on_top_that_cannot_write_its_marker_says_so(env):
    env.fs = FailingFS(1)
    out = start_preset(env, p, {"skin"}, "on_top", "")
    assert (out.ok, out.reason) == (False, "save_failed") and "No space left on device" in out.detail


# ---- Smart reset ----------------------------------------------------------------------------------


def test_smart_reset_backs_up_saves_logins_removes_and_marks(env):
    home = env.paths.home
    out = smart(env)
    m = read_preset_marker(env.fs, env.paths)
    assert out.ok and os.path.basename(out.backup).startswith("auto-") and os.path.exists(out.backup)
    assert m.mode == "smart" and m.applied_at != "" and not os.path.exists(env.paths.applying)
    assert m.parts == [k for k in part_keys(p) if k in ALL_BUT_ALIVEGR]
    assert preset_from_dict(m.preset) == select_parts(p, ALL_BUT_ALIVEGR)
    assert read_json(env.fs, preset_logins(env)) == {"plugin.video.seren": {"trakt.auth": "T"}}
    assert os.path.isdir(os.path.join(home, "addons", "plugin.video.alivegr"))
    assert not os.path.exists(os.path.join(home, "addons", "plugin.video.umbrella"))
    assert not addon(env, "skin.confluence") and not addon(env, "plugin.video.seren")
    assert env.ui.stages() == ["backup", "reset"]
    assert out.detail == "" and isinstance(out.report, ApplyReport)
    assert "plugin.video.umbrella" in out.report.removed_addons
    assert not os.path.exists(os.path.join(env.temp, "cache.tmp"))


def test_smart_reset_keeps_what_was_left_unticked(env):
    out = start_preset(env, p, ALL_BUT_ALIVEGR - {"skin", "language"}, "smart", "skin.confluence")
    assert out.ok and addon(env, "skin.confluence") and addon(env, "script.module.skinhelper")
    assert addon(env, "resource.language.el_gr") and addon(env, "plugin.video.alivegr")
    assert not addon(env, "plugin.video.umbrella")


def test_smart_reset_marker_carries_the_token_of_its_removal(env):
    env.fs = LockingFS({"applying.json"})  # the applying marker cannot be removed once the removal is done
    out = smart(env)
    applying = read_applying(env.fs, env.paths)
    assert out.ok and "cannot remove the applying marker" in out.detail
    assert (applying.build_id, applying.version, applying.backup) == ("confluence-gr", "1.0.0", out.backup)
    assert read_preset_marker(env.fs, env.paths).applied_at == applying.started_at  # first start: a leftover


def test_smart_reset_warns_about_logins_it_could_not_read(env):
    LocalFS().write_bytes(
        os.path.join(env.paths.home, "userdata", "addon_data", "plugin.video.seren", "settings.xml"), b"<settings"
    )
    out = smart(env)
    assert out.ok and out.detail.startswith("Logins not saved for: plugin.video.seren: ")
    assert read_json(env.fs, preset_logins(env)) == {}


def test_smart_reset_without_room_for_a_backup_is_refused(env):
    env.free_bytes = lambda: 1
    out = start_preset(env, p, ALL_BUT_ALIVEGR, "smart", "")
    assert out.reason == "no_space" and read_preset_marker(env.fs, env.paths) is None
    assert os.path.isdir(os.path.join(env.paths.home, "addons", "plugin.video.umbrella"))
    assert "MB needed" in out.detail and backups(env) == []


@pytest.mark.parametrize("error", [
    PermissionError(13, "Permission denied", "settings.xml"),
    StoreUnreadableError("plugin.video.fenlight: database is locked"),
])  # fmt: skip
def test_smart_reset_with_unreadable_logins_stops_before_removing(env, monkeypatch, error):
    def unreadable(fs, home, km, skipped=None):
        raise error

    monkeypatch.setattr(installer, "collect_logins", unreadable)
    out = smart(env)
    assert out.reason == "logins_unreadable" and str(error) in out.detail
    assert_untouched_after_backup(env, out)


def test_smart_reset_that_cannot_save_its_logins_stops_before_removing(env):
    write_record(env.fs, env.paths, RECORD)  # the backup's record sidecar is the last write before the logins
    env.fs = FailingFS(1, after_path_suffix=".record.json")
    out = smart(env)
    assert out.reason == "save_failed" and "No space left on device" in out.detail
    assert_untouched_after_backup(env, out)


@pytest.mark.parametrize("after", ["preset_logins.json", "applying.json"])  # applying.json, then the marker
def test_smart_reset_that_cannot_write_its_markers_stops_before_removing(env, after):
    env.fs = FailingFS(1, after_path_suffix=after)
    out = smart(env)
    assert out.reason == "save_failed" and "No space left on device" in out.detail
    assert_untouched_after_backup(env, out)


@pytest.mark.parametrize("after", [".logins.json", "preset_logins.json", "applying.json"])  # the backup's sidecar
def test_a_smart_reset_that_cannot_save_puts_back_what_an_older_preset_left(env, after):
    logins = older_preset(env)
    env.fs = FailingFS(1, after_path_suffix=after)  # the logins, applying.json, the marker cannot be written
    out = smart(env)
    assert out.reason == "save_failed"
    assert_untouched_after_backup(env, out, marker=OLDER_MARKER, logins=logins)


def test_a_rolled_back_smart_reset_puts_back_what_an_older_preset_left(env, monkeypatch):
    logins = older_preset(env)
    monkeypatch.setattr(installer, "smart_remove", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    assert smart(env).reason == "apply_failed_restored"
    assert_older_preset_state(env, OLDER_MARKER, logins)


def test_smart_reset_merges_its_logins_into_those_an_older_phase_b_still_holds(env):
    older_preset(env)
    write_json(env.fs, preset_logins(env), dict(OLDER_LOGINS, damaged="not a login store"))
    assert smart(env).ok
    assert read_json(env.fs, preset_logins(env)) == {
        "plugin.video.seren": {"trakt.auth": "T", "rd.auth": "R"},  # the new value wins, the old-only one stays
        "plugin.video.realdebrid": {"access_token": "A"},  # only the older file holds it
    }
    assert read_preset_marker(env.fs, env.paths).preset_id == "confluence-gr"  # the older marker is replaced


def test_smart_reset_over_a_damaged_older_logins_file_saves_its_own(env):
    LocalFS().write_bytes(preset_logins(env), b"{not json")
    assert smart(env).ok
    assert read_json(env.fs, preset_logins(env)) == {"plugin.video.seren": {"trakt.auth": "T"}}


def test_a_removal_that_raises_restores_the_backup(env, monkeypatch):
    write_record(env.fs, env.paths, RECORD)
    record_before = read(env.paths.record)
    monkeypatch.setattr(installer, "smart_remove", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    out = start_preset(env, p, ALL_BUT_ALIVEGR, "smart", "")
    assert out.reason == "apply_failed_restored" and read_pending(env.fs, env.paths).mode == "restore"
    assert read_preset_marker(env.fs, env.paths) is None and not os.path.exists(preset_logins(env))
    assert "disk" in out.detail and read(env.paths.record) == record_before


def test_a_smart_reset_that_cannot_mark_its_removal_done_is_rolled_back(env):
    older_build(env)
    gave_up = read(gave_up_path(env.paths))
    env.fs = FailingFS(1, after_path_suffix="preset_pending.json")  # the removal writes nothing: the marker is next
    out = smart(env)
    assert out.reason == "apply_failed_restored" and read_pending(env.fs, env.paths).mode == "restore"
    assert addon(env, "plugin.video.umbrella") and addon(env, "skin.confluence")  # the backup is back
    assert read_preset_marker(env.fs, env.paths) is None and not os.path.exists(preset_logins(env))
    assert read(gave_up_path(env.paths)) == gave_up  # forgotten after the removal, put back with the home


def test_a_smart_reset_writes_applying_before_its_marker(env):
    env.fs = DiesAtTheMarker()
    with pytest.raises(KodiDied):
        smart(env)
    applying = read_applying(env.fs, env.paths)  # first start sees an interrupted reset and offers its backup
    assert (applying.build_id, os.path.exists(applying.backup)) == ("confluence-gr", True)
    assert read_preset_marker(env.fs, env.paths) is None  # Phase B never runs over a home that was not reset
    assert addon(env, "plugin.video.umbrella")


def test_smart_reset_forgets_an_older_builds_unfinished_setup(env):
    older_build(env)
    assert smart(env).ok
    assert not os.path.exists(env.paths.pending) and not os.path.exists(gave_up_path(env.paths))
    assert read_preset_marker(env.fs, env.paths).preset_id == "confluence-gr"


# ---- both resets: never without their backup ------------------------------------------------------


@pytest.mark.parametrize("reset", [smart, full_reset], ids=["smart", "full"])
def test_a_failed_backup_leaves_no_zip_keeps_older_backups_and_changes_nothing(env, reset):
    older_backup(env)
    write_record(env.fs, env.paths, RECORD)
    before = snapshot(env.paths.home)
    env.fs = FailingFS(1)  # the backup's record sidecar cannot be written: a backup is its zip and record, or nothing
    out = reset(env)
    assert (out.ok, out.reason, out.backup) == (False, "backup_failed", "")
    assert "No space left on device" in out.detail
    assert os.listdir(env.paths.backups) == [OLDER_BACKUP]
    assert snapshot(env.paths.home) == before and read_record(LocalFS(), env.paths) == RECORD
    assert read_preset_marker(env.fs, env.paths) is None and not os.path.exists(env.paths.applying)


# ---- FULL reset -----------------------------------------------------------------------------------


def test_full_reset_backs_up_then_wipes_and_forgets_the_preset(env):
    fs, paths = env.fs, env.paths
    write_record(fs, paths, RECORD)
    write_json(fs, paths.pending_logins, {"plugin.video.seren": {"trakt.auth": "T"}})
    write_json(fs, preset_logins(env), {"plugin.video.seren": {"trakt.auth": "T"}})
    write_json(fs, keep_logins(env), {"plugin.video.seren": {"trakt.auth": "T"}})
    write_json(fs, paths.pending, {"build_id": "old"})
    write_json(fs, gave_up_path(paths), {"build_id": "old"})  # "Finish setup" must not re-run it on the wiped home
    write_json(fs, keep_files(env), {"favourites": "PGZhdm91cml0ZXMvPg=="})
    write_preset_marker(fs, paths, PresetMarker("confluence-gr", "Confluence GR", "1.0.0", "smart", ["skin"], {}))
    out = full_reset(env)
    assert out.ok and os.path.exists(out.backup) and read_record(env.fs, env.paths) is None
    assert not any(os.path.exists(x) for x in (env.paths.pending_logins, env.paths.preset_marker, env.paths.applying))
    assert not any(os.path.exists(x) for x in (paths.pending, preset_logins(env), keep_logins(env)))
    assert not os.path.exists(gave_up_path(paths)) and not firstrun.setup_unfinished(fs, paths)
    assert not os.path.exists(keep_files(env))
    assert not os.path.exists(full_reset_done_path(paths))  # the token goes with applying.json
    assert sorted(os.listdir(os.path.join(env.paths.home, "addons"))) == ["broken.addon", "inputstream.adaptive",
        "plugin.program.vagval", "repository.vagval", "script.module.certifi"]  # fmt: skip
    assert not os.path.exists(os.path.join(paths.home, "userdata", "Database", "MyVideos131.db"))
    assert env.ui.stages() == ["backup", "reset"] and out.detail == "" and isinstance(out.report, ApplyReport)


def test_full_reset_names_its_backup_while_it_removes(env, monkeypatch):
    seen = []
    spy = lambda fs, h, t: seen.append(read_applying(fs, env.paths)) or ApplyReport([])  # noqa: E731
    monkeypatch.setattr(installer, "full_remove", spy)
    out = full_reset(env)
    assert (seen[0].build_id, seen[0].backup) == ("full-reset", out.backup)
    assert os.path.basename(out.backup) == "full-%s.zip" % seen[0].version  # the backup's stamp


def test_full_reset_leaves_its_token_when_the_applying_marker_stays(env):
    env.fs = LockingFS({"applying.json"})
    out = full_reset(env)
    applying = read_applying(env.fs, env.paths)
    assert out.ok and "cannot remove the applying marker" in out.detail and applying.build_id == "full-reset"
    assert read_json(env.fs, full_reset_done_path(env.paths)) == {"started_at": applying.started_at}


def test_full_reset_without_a_backup_wipes_without_making_one_or_pruning_the_old_one(env, monkeypatch):
    older = os.path.join(env.paths.backups, "full-20200101-000000.zip")
    LocalFS().write_bytes(older, b"PK older full backup")
    env.free_bytes = lambda: 1  # no room for a backup: none is needed
    seen = []
    spy = lambda fs, h, t: seen.append(read_applying(fs, env.paths)) or ApplyReport([])  # noqa: E731
    monkeypatch.setattr(installer, "full_remove", spy)
    out = full_reset(env, backup=False)
    assert out.ok and out.backup == "" and backups(env) == ["full-20200101-000000.zip"]
    assert (seen[0].build_id, seen[0].backup) == ("full-reset", "") and seen[0].version
    assert env.ui.stages() == ["reset"] and not os.path.exists(env.paths.applying)


def test_full_reset_backup_true_is_the_default_and_makes_the_full_backup(env):
    out = full_reset(env, backup=True)
    assert out.ok and os.path.basename(out.backup).startswith("full-") and backups(env) == [os.path.basename(out.backup)]


def test_a_failed_full_reset_without_a_backup_ends_as_the_no_backup_failure(env):
    env.fs = FailingFS(1, after_path_suffix="applying.json")  # full_remove's guisettings.xml write fails
    out = full_reset(env, backup=False)
    assert (out.ok, out.reason, out.backup) == (False, "apply_failed", "") and backups(env) == []


# ---- deleting a backup ------------------------------------------------------------------------------


def a_backup(env, name="manual-20261021-093000.zip", sidecars=True):
    path = os.path.join(env.paths.backups, name)
    LocalFS().write_bytes(path, b"PK backup")
    if sidecars:
        LocalFS().write_bytes(path + installer.LOGINS_SUFFIX, b"{}")
        LocalFS().write_bytes(path + installer.RECORD_SUFFIX, b"{}")
    return path


def test_delete_backup_removes_the_zip_and_its_sidecars(env):
    path = a_backup(env)
    other = a_backup(env, "auto-20261020-100000.zip")
    assert installer.delete_backup(env.fs, env.paths, "manual-20261021-093000.zip") == []
    assert not any(os.path.exists(path + suffix) for suffix in ("", installer.LOGINS_SUFFIX, installer.RECORD_SUFFIX))
    assert os.path.exists(other) and os.path.exists(other + installer.LOGINS_SUFFIX)


def test_delete_backup_returns_the_sidecars_it_could_not_delete(env):
    path = a_backup(env)
    env.fs = LockingFS({os.path.basename(path) + installer.LOGINS_SUFFIX})
    assert installer.delete_backup(env.fs, env.paths, os.path.basename(path)) == [path + installer.LOGINS_SUFFIX]
    assert not os.path.exists(path) and not os.path.exists(path + installer.RECORD_SUFFIX)


def test_check_backup_deletable_passes_a_backup_nothing_needs(env):
    path = a_backup(env)
    assert installer.check_backup_deletable(env.fs, env.paths, os.path.basename(path)) is None
    assert os.path.exists(path) and os.path.exists(path + installer.LOGINS_SUFFIX)  # it only checks


def test_check_backup_deletable_refuses_the_one_an_unfinished_reset_needs_and_a_missing_one(env):
    path = a_backup(env)
    write_applying(env.fs, env.paths, Applying("full-reset", "20261021-093000", path, "2026-12-19 09:00:00"))
    with pytest.raises(installer.BackupInUse):
        installer.check_backup_deletable(env.fs, env.paths, os.path.basename(path))
    with pytest.raises(installer.BackupGone):
        installer.check_backup_deletable(env.fs, env.paths, "auto-20261020-100000.zip")
    assert os.path.exists(path)


def test_delete_backup_works_without_sidecars(env):
    path = a_backup(env, sidecars=False)
    installer.delete_backup(env.fs, env.paths, os.path.basename(path))
    assert not os.path.exists(path)


@pytest.mark.parametrize("name", ["", "../x.zip", "manual-20261021-093000.zip.logins.json", "notes.txt", "a/b-20261021-093000.zip",
                                  "Manual-20261021-093000.zip"])
def test_delete_backup_refuses_names_that_are_not_listed_backups(env, name):
    keep = a_backup(env)
    with pytest.raises(installer.BackupGone):
        installer.delete_backup(env.fs, env.paths, name)
    assert os.path.exists(keep)


def test_delete_backup_of_a_backup_that_is_gone(env):
    with pytest.raises(installer.BackupGone):
        installer.delete_backup(env.fs, env.paths, "manual-20261021-093000.zip")


def test_delete_backup_refuses_the_one_an_unfinished_reset_needs(env):
    path = a_backup(env)
    write_applying(env.fs, env.paths, Applying("full-reset", "20261021-093000", path, "2026-12-19 09:00:00"))
    with pytest.raises(installer.BackupInUse):
        installer.delete_backup(env.fs, env.paths, os.path.basename(path))
    assert os.path.exists(path) and os.path.exists(path + installer.LOGINS_SUFFIX)
    installer.delete_backup(env.fs, env.paths, a_backup_name(env))  # any other backup still goes


def a_backup_name(env):
    return os.path.basename(a_backup(env, "auto-20261020-100000.zip"))


def test_delete_backup_refuses_everything_when_applying_json_is_unreadable(env):
    path = a_backup(env)
    LocalFS().write_bytes(env.paths.applying, b"{not json")
    with pytest.raises(installer.BackupInUse):
        installer.delete_backup(env.fs, env.paths, os.path.basename(path))
    assert os.path.exists(path)


def test_full_reset_without_room_for_a_backup_is_refused(env):
    env.free_bytes = lambda: 1
    before = snapshot(env.paths.home)
    out = full_reset(env)
    assert (out.ok, out.reason) == (False, "no_space") and snapshot(env.paths.home) == before and backups(env) == []


def test_full_reset_is_refused_while_a_change_is_unfinished(env):
    write_applying(env.fs, env.paths, Applying("x", "1", "", "2026-12-19 09:00:00"))
    before = snapshot(env.paths.home)
    assert full_reset(env).reason == "unfinished_install" and snapshot(env.paths.home) == before


def test_a_full_reset_removal_that_raises_restores_the_backup(env):
    env.fs = FailingFS(1, after_path_suffix="applying.json")  # full_remove's guisettings.xml write fails
    out = full_reset(env)
    assert out.reason == "apply_failed_restored" and read_pending(env.fs, env.paths).mode == "restore"
    assert addon(env, "plugin.video.umbrella") and addon(env, "skin.confluence")


@pytest.mark.parametrize("stuck", ["gave_up.json", PRESET_LOGINS, installer.KEEP_FILES_JSON])
def test_a_rolled_back_full_reset_puts_back_what_it_had_forgotten(env, stuck):
    fs, paths = env.fs, env.paths
    write_record(fs, paths, RECORD)
    record_before = read(paths.record)
    write_preset_marker(fs, paths, OLDER_MARKER)
    write_json(fs, paths.pending_logins, {"plugin.video.realdebrid": {"access_token": "A"}})
    write_json(fs, preset_logins(env), {"plugin.video.seren": {"trakt.auth": "T"}})
    write_json(fs, gave_up_path(paths), {"build_id": "main", "attempts": 4})
    write_json(fs, keep_files(env), {"favourites": "PGZhdm91cml0ZXMvPg=="})
    kept = {path: read(path) for path in (
        paths.preset_marker, paths.pending_logins, preset_logins(env), gave_up_path(paths), keep_files(env),
    )}  # fmt: skip
    env.fs = LockingFS({stuck})  # one of the files a FULL reset forgets cannot be removed
    out = full_reset(env)
    assert out.reason == "apply_failed_restored" and stuck in out.detail
    assert addon(env, "plugin.video.umbrella") and read(paths.record) == record_before
    assert {path: read(path) for path in kept} == kept
    assert not os.path.exists(full_reset_done_path(paths))


def test_saved_logins_survive_a_smart_then_a_full_reset_beside_the_full_resets_backup(env):
    assert smart(env).ok  # Seren is gone from the home: its login waits in keep/preset_logins.json for Phase B
    out = full_reset(env)  # backups never hold the wizard's folder: the login is in its logins sidecar
    assert out.ok and not os.path.exists(preset_logins(env))
    assert read_json(env.fs, out.backup + ".logins.json") == {"plugin.video.seren": {"trakt.auth": "T"}}
    assert restore_backup(env, out.backup).ok
    assert read_json(env.fs, env.paths.pending_logins) == {"plugin.video.seren": {"trakt.auth": "T"}}


def test_a_smart_reset_after_a_full_reset_keeps_the_full_resets_backup(env):
    """I3: the FULL reset's backup is labelled "full": a smart reset prunes only the older automatic backups, so the
    way back to the setup from before the FULL reset stays, with the logins kept beside it."""
    write_json(env.fs, env.paths.pending_logins, {"plugin.video.realdebrid": {"access_token": "A"}})
    older_backup(env)
    full = full_reset(env)
    assert full.ok and os.path.basename(full.backup).startswith("full-")
    assert read_json(env.fs, full.backup + ".logins.json") == {"plugin.video.realdebrid": {"access_token": "A"}}
    assert OLDER_BACKUP in backups(env)  # a FULL reset prunes only older FULL reset backups
    after = smart(env)
    assert after.ok and os.path.basename(after.backup).startswith("auto-")
    assert backups(env) == sorted([os.path.basename(after.backup), os.path.basename(full.backup)])
    assert os.path.exists(full.backup + ".logins.json")
    assert restore_backup(env, full.backup).ok
    assert addon(env, "plugin.video.umbrella") and addon(env, "skin.confluence")  # the home from before both
    assert read_json(env.fs, env.paths.pending_logins)["plugin.video.realdebrid"] == {"access_token": "A"}


def test_only_the_next_full_reset_prunes_a_full_resets_backup(env):
    first = full_reset(env).backup
    LocalFS().write_bytes(first + ".record.json", b"{}")
    second = full_reset(env).backup
    assert first != second and backups(env) == [os.path.basename(second)]
    assert not os.path.exists(first + ".record.json") and not os.path.exists(first + ".logins.json")
