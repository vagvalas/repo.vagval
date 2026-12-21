"""The PresetOps contract (setting coercion, the repository check) and Phase B, run_preset_setup
(vagval/core/presetrun.py)."""

import os
import xml.etree.ElementTree as ET

import pytest
from helpers import Clock, FailingFS, FakePresetOps, LockingFS, preset_dict, read

from vagval.core.fs import LocalFS
from vagval.core.keepmap import load_keepmap
from vagval.core.presetrun import (
    SetupUI,
    coerce_setting_value,
    ensure_repository,
    replaced_addons,
    retry_parts,
    run_preset_setup,
)
from vagval.core.presets import part_keys, preset_from_dict, preset_to_dict, select_parts
from vagval.core.record import (
    PRESET_LOGINS,
    InstallRecord,
    PresetMarker,
    WizardPaths,
    read_json,
    read_preset_marker,
    read_record,
    write_json,
    write_preset_marker,
    write_record,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))
p = preset_from_dict(preset_dict())
ALL = part_keys(p)
INSTALLABLE = {"resource.language.el_gr", "skin.confluence", "plugin.video.alivegr", "plugin.video.umbrella",
               "service.subtitles.greeksubs"}  # fmt: skip


class RecordingUI(SetupUI):
    def __init__(self):
        self.steps = []  # (code, subject)
        self.counts = []  # (done, total)

    def step(self, code, subject, done, total):
        self.steps.append((code, subject))
        self.counts.append((done, total))


def at(tmp_path):
    return LocalFS(), WizardPaths.from_home(str(tmp_path))


def marker_for(ticked, mode="on_top", **over):
    return PresetMarker(p.id, p.name, p.version, mode, [k for k in ALL if k in ticked],
                        preset_to_dict(select_parts(p, ticked)), **over)  # fmt: skip


def put_addon(paths, folder, addon_id, *extra):
    """An addon folder in the home, holding addon.xml with addon_id and the extra file names given."""
    path = os.path.join(paths.home, "addons", folder)
    LocalFS().write_bytes(os.path.join(path, "addon.xml"), b'<addon id="%s" version="1"/>' % addon_id.encode())
    for name in extra:
        LocalFS().write_bytes(os.path.join(path, name), b"x")
    return path


def preset_logins(paths):
    return os.path.join(paths.keep, PRESET_LOGINS)


@pytest.mark.parametrize("current, value, expected", [
    (True, "true", True), (False, "FALSE", False), (3, "38", 38), (1.5, "2.25", 2.25),
    (["English"], "Greek,English", ["Greek", "English"]), ([], "", []), ([1], "2,3", [2, 3]),
    ("x", "Ελληνικά", "Ελληνικά"), (None, "v", "v")])
def test_coerce_setting_value(current, value, expected):
    assert coerce_setting_value(current, value) == expected


def test_coerce_refuses_a_number_that_does_not_parse():
    with pytest.raises(ValueError):
        coerce_setting_value(3, "big")


def test_ensure_repository_enables_refreshes_and_waits():
    ops = FakePresetOps(present={"repository.vagval"}, disabled={"repository.vagval"})
    assert ensure_repository(ops) and ops.enabled_calls == [("repository.vagval", True)]
    assert (ops.refreshed, ops.waits) == (1, [10.0])


def test_ensure_repository_without_the_repository_is_false():
    ops = FakePresetOps()
    assert not ensure_repository(ops) and ops.refreshed == 0 and ops.waits == []


def test_coerce_list_with_the_delimiter_and_element_type_kodi_gives():
    assert coerce_setting_value(["x"], "English QWERTY|Greek QWERTY", "|", "string") == ["English QWERTY", "Greek QWERTY"]
    assert coerce_setting_value([], "poster, fanart", ", ", "string") == ["poster", "fanart"]
    assert coerce_setting_value([], "0,1", ",", "integer") == [0, 1]
    assert coerce_setting_value([1], " 2 ,, 3 ") == [2, 3]  # no element type: the current list's, items stripped
    with pytest.raises(ValueError):
        coerce_setting_value([], "0,x", ",", "integer")


def test_ensure_repository_already_enabled_is_not_enabled_again():
    ops = FakePresetOps(present={"repository.vagval"})
    assert ensure_repository(ops) and ops.enabled_calls == []
    assert (ops.refreshed, ops.waits) == (1, [10.0])



# ---- Phase B ---------------------------------------------------------------------------------------


def test_no_marker_is_none(tmp_path):
    fs, paths = at(tmp_path)
    assert run_preset_setup(fs, paths, FakePresetOps(), KM, RecordingUI(), Clock()) is None


def test_full_run_installs_in_order_applies_settings_and_records(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE)
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.install_calls == ["resource.language.el_gr", "skin.confluence", "plugin.video.alivegr",
                                 "plugin.video.umbrella", "service.subtitles.greeksubs"]
    assert [k for k, _ in ops.kodi_set][:2] == ["locale.language", "locale.country"]
    assert ops.events.index("skin:skin.confluence") < ops.events.index("set:lookandfeel.font")
    assert ops.skin_settings == [("autoscroll", True), ("homemenunoradiobutton", False)]
    assert ops.addon_settings == {("plugin.video.umbrella", "sources.timeout"): "30",
                                  ("plugin.video.umbrella", "appearance.theme"): "1"}
    assert (r.status, r.failures, r.retry) == ("ready", [], [])
    assert r.login_hints == [("Umbrella", "Open Umbrella \u2192 Settings \u2192 Accounts to sign in to Real-Debrid")]
    rec = read_record(fs, paths)
    assert (rec.build_id, rec.version, rec.complete, rec.parts, rec.failed_parts) == ("confluence-gr", "1.0.0", True, ALL, [])
    assert read_preset_marker(fs, paths) is None


def test_full_run_result_names_what_it_installed(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE)
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert (r.name, r.version, r.notes) == ("Confluence GR", "1.0.0", ["installable ids Kodi reported: 0"])
    assert r.installed == ["resource.language.el_gr", "skin.confluence", "plugin.video.alivegr",
                           "plugin.video.umbrella", "service.subtitles.greeksubs"]
    assert read_record(fs, paths).addons == r.installed
    assert r.labels["plugin.video.umbrella"] == "Umbrella" and r.labels["skin.confluence"] == "skin.confluence"
    assert ops.events.index("set:general.addonupdates") < ops.events.index("skin:skin.confluence")


def test_the_ui_hears_each_step_of_this_run(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE)
    write_preset_marker(fs, paths, marker_for(ALL, mode="smart"))
    ui = RecordingUI()
    run_preset_setup(fs, paths, ops, KM, ui, Clock())
    assert ui.steps == [
        ("repository", "repository.vagval"), ("replace", "plugin.video.AliveGR"),
        ("install", "resource.language.el_gr"), ("install", "skin.confluence"), ("install", "AliveGR"),
        ("install", "Umbrella"), ("install", "GreekSubs"), ("settings", "language"), ("settings", "subtitles"),
        ("settings", "kodi_settings"), ("skin", "skin.confluence"), ("settings", "kodi_settings"),
        ("layout", "Umbrella"), ("logins", ""),
    ]  # fmt: skip
    assert ui.counts == [(n, 14) for n in range(14)]


def test_failed_install_is_recorded_and_the_rest_goes_on(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE - {"plugin.video.umbrella"})
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert r.status == "partial" and r.failures == ["install:plugin.video.umbrella", "layout-missing:plugin.video.umbrella"]
    assert r.retry == ["addon:plugin.video.umbrella", "layout:plugin.video.umbrella"] and r.login_hints == []
    assert "service.subtitles.greeksubs" in ops.install_calls and read_record(fs, paths).failed_parts == r.retry
    assert "plugin.video.umbrella" not in r.installed and "plugin.video.umbrella" not in read_record(fs, paths).addons


def test_resume_skips_done_steps(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval", "resource.language.el_gr", "skin.confluence"}, installable=INSTALLABLE)
    write_preset_marker(fs, paths, marker_for(ALL, done=["repository", "install:resource.language.el_gr", "install:skin.confluence"]))
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.install_calls == ["plugin.video.alivegr", "plugin.video.umbrella", "service.subtitles.greeksubs"] and ops.refreshed == 0


def test_a_present_addon_is_enabled_instead_of_installed(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval", "plugin.video.umbrella"}, disabled={"plugin.video.umbrella"})
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.umbrella"}))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.install_calls == [] and ("plugin.video.umbrella", True) in ops.enabled_calls
    assert (r.status, r.installed) == ("ready", ["plugin.video.umbrella"])


def test_an_addon_kodis_repositories_do_not_have_fails_at_once_like_a_timeout(tmp_path):
    """I2: Kodi is asked once per run which addons it can install (case aside); one it cannot is not waited for: it
    fails at once, and is retried like an install that timed out."""
    fs, paths = at(tmp_path)
    known = {"Resource.Language.El_GR", "SKIN.confluence", "plugin.video.AliveGR", "service.subtitles.greeksubs"}
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE, known=known)
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert "plugin.video.umbrella" not in ops.install_calls and len(ops.install_calls) == 4
    assert r.failures == ["install:plugin.video.umbrella", "layout-missing:plugin.video.umbrella"]
    assert r.retry == ["addon:plugin.video.umbrella", "layout:plugin.video.umbrella"]
    assert read_record(fs, paths).failed_parts == r.retry
    assert r.notes == ["installable ids Kodi reported: 4", "installable ids Kodi reported: 4",
                       "install:plugin.video.umbrella: not available in Kodi's repositories"]  # fmt: skip
    assert ops.known_asked == 2 and ops.waits[-12:] == [5] * 12


def test_an_addon_kodis_repositories_have_is_installed(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE, known=INSTALLABLE)
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert len(ops.install_calls) == 5 and (r.status, r.failures, r.notes) == (
        "ready", [], ["installable ids Kodi reported: %d" % len(INSTALLABLE)])
    assert ops.known_asked == 1


def test_installs_are_waited_for_when_kodi_does_not_say_what_it_can_install(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable={"plugin.video.alivegr"}, known=set())
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.alivegr", "addon:plugin.video.umbrella"}))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.install_calls == ["plugin.video.alivegr", "plugin.video.umbrella"]  # an empty answer says nothing
    assert (r.failures, r.notes) == (["install:plugin.video.umbrella"], ["installable ids Kodi reported: 0"])


def test_an_id_that_appears_on_the_second_query_is_installed(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE,
                        known=INSTALLABLE - {"plugin.video.umbrella"}, known_later=[INSTALLABLE])  # fmt: skip
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert (r.status, r.failures) == ("ready", []) and "plugin.video.umbrella" in ops.install_calls
    assert ops.known_asked == 2 and [w for w in ops.waits if w == 5] == [5] * 12
    assert r.notes == ["installable ids Kodi reported: 4", "installable ids Kodi reported: 5"]


def test_an_id_missing_twice_fails_after_one_bounded_wait_and_kodi_is_asked_once_more_per_run(tmp_path):
    fs, paths = at(tmp_path)
    known = INSTALLABLE - {"plugin.video.umbrella", "service.subtitles.greeksubs"}
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE, known=known)
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert "install:plugin.video.umbrella" in r.failures and "install:service.subtitles.greeksubs" in r.failures
    assert ops.known_asked == 2 and [w for w in ops.waits if w == 5] == [5] * 12  # one wait, one re-query


def test_shutdown_during_the_requery_wait_stops_the_run_without_a_failure(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE,
                        known=INSTALLABLE - {"plugin.video.umbrella"}, abort_in_wait=True)  # fmt: skip
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    m = read_preset_marker(fs, paths)
    assert r.status == "aborted" and m.failed == [] and "install:plugin.video.umbrella" not in m.done
    assert ops.known_asked == 1 and ops.waits.count(5) == 1 and read_record(fs, paths) is None


def test_kodi_is_not_asked_what_it_can_install_when_nothing_needs_installing(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval", "plugin.video.umbrella"}, known=set())
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.umbrella"}))
    assert run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock()).status == "ready"
    assert ops.known_asked == 0


def test_without_the_repository_installs_still_try(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(installable={"plugin.video.umbrella"})
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.umbrella"}))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.install_calls == ["plugin.video.umbrella"]
    assert (r.status, r.failures, r.retry) == ("partial", ["repository"], [])


def test_settings_only_needs_no_repository(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps()
    write_preset_marker(fs, paths, marker_for({"subtitles"}))
    ui = RecordingUI()
    r = run_preset_setup(fs, paths, ops, KM, ui, Clock())
    assert ui.steps == [("settings", "subtitles")] and ops.refreshed == 0 and r.status == "ready"
    assert [k for k, _ in ops.kodi_set] == ["subtitles.languages", "subtitles.fontsize", "subtitles.colorpick",
                                            "subtitles.tv", "locale.subtitlelanguage"]  # fmt: skip


def test_the_bundled_english_needs_no_repository(tmp_path):  # M8
    """resource.language.en_gb comes with Kodi: setting English installs nothing, so no repository step runs."""
    fs, paths = at(tmp_path)
    english = preset_from_dict(preset_dict(language={"locale.language": "resource.language.en_gb"}))
    write_preset_marker(fs, paths, PresetMarker(english.id, english.name, english.version, "on_top", ["language"],
                                                preset_to_dict(select_parts(english, ["language"]))))  # fmt: skip
    ops = FakePresetOps(present={"resource.language.en_gb"})  # no repository.vagval
    ui = RecordingUI()
    r = run_preset_setup(fs, paths, ops, KM, ui, Clock())
    assert ui.steps == [("install", "resource.language.en_gb"), ("settings", "language")]
    assert (r.status, r.failures, ops.refreshed, ops.install_calls) == ("ready", [], 0, [])


def test_each_step_is_saved_before_the_next_and_shutdown_keeps_the_marker(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE, abort_after_installs=2)
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    m = read_preset_marker(fs, paths)
    assert r.status == "aborted" and m.done[-1] == "install:skin.confluence" and m.attempts == 1
    assert read_record(fs, paths) is None


def test_a_setup_never_starts_while_kodi_shuts_down_and_counts_no_attempt(tmp_path):
    """F1: Kodi is already shutting down: "aborted" before the attempt is counted, the marker as it was."""
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE, abort_after_installs=0)
    write_preset_marker(fs, paths, marker_for(ALL, attempts=2))
    before = read(paths.preset_marker)
    ui = RecordingUI()
    r = run_preset_setup(fs, paths, ops, KM, ui, Clock())
    assert (r.status, r.failures, r.retry, r.name) == ("aborted", [], [], "Confluence GR")
    assert read(paths.preset_marker) == before and ops.events == [] and ui.steps == []
    assert read_record(fs, paths) is None


def test_an_install_cut_short_by_shutdown_is_no_failure_and_runs_again(tmp_path):
    fs, paths = at(tmp_path)  # the 4th install (Umbrella) fails because Kodi is shutting down
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE - {"plugin.video.umbrella"},
                        abort_after_installs=4)  # fmt: skip
    write_preset_marker(fs, paths, marker_for(ALL))
    assert run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock()).status == "aborted"
    m = read_preset_marker(fs, paths)
    assert (m.done[-1], m.failed) == ("install:plugin.video.alivegr", [])
    ops = FakePresetOps(present={"repository.vagval", "plugin.video.alivegr"}, installable=INSTALLABLE)
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.install_calls[0] == "plugin.video.umbrella" and (r.status, r.failures) == ("ready", [])


def test_failures_are_saved_with_their_step_and_reported_after_a_resume(tmp_path):
    fs, paths = at(tmp_path)  # Umbrella fails; Kodi shuts down once GreekSubs (the 5th install) is in
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE - {"plugin.video.umbrella"},
                        abort_after_installs=5)  # fmt: skip
    write_preset_marker(fs, paths, marker_for(ALL))
    assert run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock()).status == "aborted"
    m = read_preset_marker(fs, paths)
    assert "install:plugin.video.umbrella" in m.done and m.failed == ["install:plugin.video.umbrella"]
    ops = FakePresetOps(present=INSTALLABLE | {"repository.vagval"})  # Umbrella came in some other way
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert (r.status, r.failures, r.retry) == ("partial", ["install:plugin.video.umbrella"], ["addon:plugin.video.umbrella"])
    assert read_record(fs, paths).failed_parts == r.retry and ops.install_calls == []


def test_the_attempt_is_counted_before_any_work(tmp_path):
    fs, paths = at(tmp_path)
    write_preset_marker(fs, paths, marker_for(ALL))
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE)
    with pytest.raises(OSError):
        run_preset_setup(FailingFS(1), paths, ops, KM, RecordingUI(), Clock())
    assert ops.events == [] and read_preset_marker(fs, paths).attempts == 0


def test_attempts_are_counted_and_capped(tmp_path):
    fs, paths = at(tmp_path)
    write_preset_marker(fs, paths, marker_for(ALL, attempts=3))
    r = run_preset_setup(fs, paths, FakePresetOps(), KM, RecordingUI(), Clock())
    assert (r.status, r.failures, r.retry) == ("gave_up", ["gave_up"], ALL) and read_preset_marker(fs, paths) is None


def test_a_smart_setup_that_gives_up_hands_its_logins_to_the_login_retry(tmp_path):
    fs, paths = at(tmp_path)
    write_json(fs, preset_logins(paths), {"plugin.video.seren": {"trakt.auth": "S"}})
    write_json(fs, paths.pending_logins, {"plugin.video.seren": {"trakt.auth": "P", "trakt.username": "U"}})
    write_preset_marker(fs, paths, marker_for(ALL, mode="smart", attempts=3, done=["repository"]))
    ops = FakePresetOps()
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert r.status == "gave_up" and ops.events == []
    assert read_json(fs, paths.pending_logins) == {"plugin.video.seren": {"trakt.auth": "S", "trakt.username": "U"}}
    assert not os.path.exists(preset_logins(paths))
    rec = read_record(fs, paths)
    assert (rec.parts, rec.failed_parts, rec.addons) == (ALL, r.retry, []) and r.retry == ALL


def test_an_unusable_preset_in_the_marker_gives_up_without_a_record(tmp_path):
    fs, paths = at(tmp_path)
    write_json(fs, preset_logins(paths), {"plugin.video.seren": {"trakt.auth": "S"}})
    write_preset_marker(fs, paths, PresetMarker(p.id, p.name, p.version, "smart", ["skin"], {"id": "Not An Id"}))
    ops = FakePresetOps()
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert (r.status, r.failures, r.name) == ("gave_up", ["gave_up"], "Confluence GR") and ops.events == []
    assert read_preset_marker(fs, paths) is None and read_record(fs, paths) is None
    assert read_json(fs, paths.pending_logins) == {"plugin.video.seren": {"trakt.auth": "S"}}
    assert not os.path.exists(preset_logins(paths))


def test_replaces_remove_the_old_folder_case_insensitively_before_installing(tmp_path):  # Review Focus 1
    fs, paths = at(tmp_path)
    old = os.path.join(paths.home, "addons", "plugin.video.AliveGR")
    os.makedirs(old)
    with open(os.path.join(old, "addon.xml"), "wb") as fh:
        fh.write(b'<addon id="plugin.video.AliveGR" version="1"/>')
    ops = FakePresetOps(present={"repository.vagval", "plugin.video.AliveGR"}, installable={"plugin.video.alivegr"})
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.alivegr"}))
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert not os.path.exists(old) and ("plugin.video.AliveGR", False) in ops.enabled_calls
    assert ops.events.index("enable:plugin.video.AliveGR:False") < ops.events.index("install:plugin.video.alivegr")


def test_replaces_match_the_addon_id_whatever_the_folder_is_called(tmp_path):
    fs, paths = at(tmp_path)
    old = put_addon(paths, "alivegr-old", "PLUGIN.VIDEO.ALIVEGR")
    data = put_addon(paths, "x", "y")  # another addon stays
    ops = FakePresetOps(present={"repository.vagval"}, installable={"plugin.video.alivegr"})
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.alivegr"}))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert not os.path.exists(old) and os.path.exists(data) and r.status == "ready"
    assert ops.events.index("enable:PLUGIN.VIDEO.ALIVEGR:False") < ops.events.index("refresh", 1)


def test_replaces_keep_the_new_addon_whose_id_differs_only_in_case(tmp_path):
    fs, paths = at(tmp_path)
    new = put_addon(paths, "plugin.video.alivegr", "plugin.video.alivegr")
    ops = FakePresetOps(present={"repository.vagval", "plugin.video.alivegr"})
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.alivegr"}))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert os.path.exists(os.path.join(new, "addon.xml")) and ops.enabled_calls == [] and ops.install_calls == []
    assert (r.status, r.installed, ops.refreshed) == ("ready", ["plugin.video.alivegr"], 1)  # the repository's only


def test_replaces_keep_the_old_addons_data(tmp_path):
    fs, paths = at(tmp_path)
    put_addon(paths, "plugin.video.AliveGR", "plugin.video.AliveGR")
    settings = os.path.join(paths.home, "userdata", "addon_data", "plugin.video.AliveGR", "settings.xml")
    fs.write_bytes(settings, b"<settings />")
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.alivegr"}))
    run_preset_setup(fs, paths, FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE), KM,
                     RecordingUI(), Clock())  # fmt: skip
    assert os.path.exists(settings)


def test_a_replaced_addon_that_leaves_files_behind_is_a_failure(tmp_path):
    fs, paths = at(tmp_path)
    put_addon(paths, "plugin.video.AliveGR", "plugin.video.AliveGR", "held.dll")
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE)
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.alivegr"}))
    r = run_preset_setup(LockingFS({"held.dll"}), paths, ops, KM, RecordingUI(), Clock())
    assert (r.status, r.failures, r.retry) == ("partial", ["replace:plugin.video.AliveGR"], ["addon:plugin.video.alivegr"])
    assert ops.install_calls == ["plugin.video.alivegr"]


def test_replaces_of_an_unticked_addon_are_left_alone(tmp_path):
    fs, paths = at(tmp_path)
    old = put_addon(paths, "plugin.video.AliveGR", "plugin.video.AliveGR")
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE)
    write_preset_marker(fs, paths, marker_for({"skin"}))
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert os.path.exists(os.path.join(old, "addon.xml")) and ops.enabled_calls == []


def test_layout_never_writes_a_keepmap_login(tmp_path):
    fs, paths = at(tmp_path)
    km = load_keepmap(b'{"schema": 1, "addons": {"plugin.video.umbrella": {"store": "xml", "settings": ["trakt.token"]}}}')
    local = preset_from_dict(preset_dict(addon_layouts={"plugin.video.umbrella": {"trakt.token": "", "sources.timeout": "30"}}))
    write_preset_marker(fs, paths, PresetMarker(local.id, local.name, local.version, "on_top", ["layout:plugin.video.umbrella"],
                                                preset_to_dict(select_parts(local, {"layout:plugin.video.umbrella"}))))
    ops = FakePresetOps(present={"plugin.video.umbrella"})
    r = run_preset_setup(fs, paths, ops, km, RecordingUI(), Clock())
    assert ops.addon_settings == {("plugin.video.umbrella", "sources.timeout"): "30"} and r.status == "ready"
    assert "addon:plugin.video.umbrella:trakt.token" not in ops.events
    assert not os.path.exists(os.path.join(paths.home, "userdata", "addon_data", "plugin.video.umbrella"))


def test_layout_never_writes_a_setting_that_looks_like_a_login(tmp_path):
    fs, paths = at(tmp_path)
    layout = {"tmdb.api.key": "k-1", "rd.pass": "p-1", "bypass.mode": "auto", "sources.timeout": "30"}
    local = preset_from_dict(preset_dict(addon_layouts={"plugin.video.umbrella": layout}))
    write_preset_marker(fs, paths, PresetMarker(local.id, local.name, local.version, "on_top", ["layout:plugin.video.umbrella"],
                                                preset_to_dict(select_parts(local, {"layout:plugin.video.umbrella"}))))
    ops = FakePresetOps(present={"plugin.video.umbrella"})
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.addon_settings == {("plugin.video.umbrella", "bypass.mode"): "auto",
                                  ("plugin.video.umbrella", "sources.timeout"): "30"} and r.status == "ready"


def test_layout_for_an_addon_that_is_not_installed_is_skipped(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps()
    write_preset_marker(fs, paths, marker_for({"layout:plugin.video.umbrella"}))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert r.failures == ["layout-missing:plugin.video.umbrella"] and r.retry == ["layout:plugin.video.umbrella"]
    assert ops.addon_settings == {} and r.status == "partial"


def test_layout_setting_kodi_does_not_keep_is_written_to_the_settings_file(tmp_path):
    fs, paths = at(tmp_path)
    settings = os.path.join(paths.home, "userdata", "addon_data", "plugin.video.umbrella", "settings.xml")
    fs.write_bytes(settings, b'<settings version="2"><setting id="appearance.theme" default="true">0</setting></settings>')
    ops = FakePresetOps(present={"plugin.video.umbrella"},
                        rejected_addon_settings={("plugin.video.umbrella", "appearance.theme")})  # fmt: skip
    write_preset_marker(fs, paths, marker_for({"layout:plugin.video.umbrella"}))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    held = [(s.get("id"), s.text, s.get("default")) for s in ET.fromstring(read(settings)).iter("setting")]
    assert held == [("appearance.theme", "1", None)]
    assert ops.addon_settings == {("plugin.video.umbrella", "sources.timeout"): "30"}
    assert r.notes == ["layout-file:plugin.video.umbrella:appearance.theme"] and r.status == "ready"


def test_settings_kodi_rejects_are_failures_with_their_part(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE,
                        rejected_settings={"subtitles.fontsize", "lookandfeel.font", "locale.country"})  # fmt: skip
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert "setting:subtitles:subtitles.fontsize" in r.failures and "subtitles" in r.retry
    assert "setting:kodi_settings:lookandfeel.font" in r.failures and "kodi_settings" in r.retry
    assert "setting:language:locale.country" in r.failures and "language" in r.retry
    assert ("subtitles.colorpick", "FFFFF44F") in ops.kodi_set  # the rest of the part is still applied


def test_skin_switch_failure_skips_skin_settings(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE, skin_ok=False)
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert "skin:skin.confluence" in r.failures and ops.skin_settings == [] and "skin" in r.retry


def test_a_skin_switch_cut_short_by_shutdown_is_no_failure(tmp_path):
    class ShutsDownAtTheSkin(FakePresetOps):
        def set_skin(self, skin):
            self.abort_after_installs = 0
            return False

    fs, paths = at(tmp_path)
    ops = ShutsDownAtTheSkin(present={"skin.confluence"})
    write_preset_marker(fs, paths, marker_for({"skin"}, done=["repository", "install:skin.confluence"]))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    m = read_preset_marker(fs, paths)
    assert r.status == "aborted" and "skin" not in m.done and m.failed == []


def test_smart_reset_restores_logins_of_present_addons_through_kodi(tmp_path):
    fs, paths = at(tmp_path)
    write_json(fs, os.path.join(paths.keep, PRESET_LOGINS), {"plugin.video.seren": {"trakt.auth": "T"},
               "plugin.video.fenlight": {"rd.token": "abc"}, "plugin.video.gone": {"x": "y"}})
    ops = FakePresetOps(present={"plugin.video.seren", "plugin.video.fenlight"})
    write_preset_marker(fs, paths, marker_for({"subtitles"}, mode="smart"))
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.addon_settings[("plugin.video.seren", "trakt.auth")] == "T"
    assert read_json(fs, paths.pending_logins) == {"plugin.video.fenlight": {"rd.token": "abc"}}
    assert not os.path.exists(os.path.join(paths.keep, PRESET_LOGINS))


def test_logins_waiting_already_are_kept_beside_the_new_ones(tmp_path):
    fs, paths = at(tmp_path)
    write_json(fs, paths.pending_logins, {"plugin.video.fenlight": {"rd.token": "old", "pm.token": "P"}})
    write_json(fs, preset_logins(paths), {"plugin.video.fenlight": {"rd.token": "new"}})
    write_preset_marker(fs, paths, marker_for({"subtitles"}, mode="smart"))
    run_preset_setup(fs, paths, FakePresetOps(present={"plugin.video.fenlight"}), KM, RecordingUI(), Clock())
    assert read_json(fs, paths.pending_logins) == {"plugin.video.fenlight": {"rd.token": "new", "pm.token": "P"}}


def test_a_login_kodi_does_not_take_is_written_to_the_settings_file(tmp_path):
    fs, paths = at(tmp_path)
    write_json(fs, preset_logins(paths), {"plugin.video.seren": {"trakt.auth": "T", "rd.auth": "R", "not.listed": "N"}})
    ops = FakePresetOps(present={"plugin.video.seren"}, rejected_addon_settings={("plugin.video.seren", "trakt.auth")})
    write_preset_marker(fs, paths, marker_for({"subtitles"}, mode="smart"))
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    settings = os.path.join(paths.home, "userdata", "addon_data", "plugin.video.seren", "settings.xml")
    assert [(s.get("id"), s.text) for s in ET.fromstring(read(settings)).iter("setting")] == [("trakt.auth", "T")]
    assert ops.addon_settings == {("plugin.video.seren", "rd.auth"): "R"}
    assert not os.path.exists(paths.pending_logins) and not os.path.exists(preset_logins(paths))


def test_smart_reset_without_saved_logins_restores_nothing(tmp_path):
    fs, paths = at(tmp_path)
    write_preset_marker(fs, paths, marker_for({"subtitles"}, mode="smart"))
    ui = RecordingUI()
    r = run_preset_setup(fs, paths, FakePresetOps(), KM, ui, Clock())
    assert r.status == "ready" and ui.steps[-1] == ("logins", "") and not os.path.exists(paths.pending_logins)


def test_on_top_has_no_logins_step(tmp_path):
    fs, paths = at(tmp_path)
    write_json(fs, preset_logins(paths), {"plugin.video.seren": {"trakt.auth": "T"}})
    before = read(preset_logins(paths))
    ops = FakePresetOps(present={"plugin.video.seren"})
    write_preset_marker(fs, paths, marker_for({"subtitles"}))
    ui = RecordingUI()
    run_preset_setup(fs, paths, ops, KM, ui, Clock())
    assert "logins" not in [code for code, _ in ui.steps] and read(preset_logins(paths)) == before
    assert ops.addon_settings == {} and not os.path.exists(paths.pending_logins)


def test_record_merges_parts_of_the_same_preset(tmp_path):
    fs, paths = at(tmp_path)
    write_record(fs, paths, InstallRecord("confluence-gr", "Confluence GR", "1.0.0", "21.0.0", "21.89.99",
                                          ["skin.confluence"], "2026-10-01 09:00:00", complete=True, parts=["skin"]))
    write_preset_marker(fs, paths, marker_for({"subtitles"}))
    run_preset_setup(fs, paths, FakePresetOps(), KM, RecordingUI(), Clock())
    rec = read_record(fs, paths)
    assert rec.parts == ["skin", "subtitles"] and "skin.confluence" in rec.addons
    assert rec.installed_at == "2026-10-20 10:00:00" and rec.complete


def test_record_merge_keeps_part_kinds_in_checklist_order(tmp_path):
    fs, paths = at(tmp_path)
    write_record(fs, paths, InstallRecord("confluence-gr", "Confluence GR", "1.0.0", "21.0.0", "21.89.99", [],
                                          "2026-10-01 09:00:00", complete=True,
                                          parts=["kodi_settings", "layout:plugin.video.umbrella"]))  # fmt: skip
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.umbrella", "skin"}))
    run_preset_setup(fs, paths, FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE), KM,
                     RecordingUI(), Clock())  # fmt: skip
    assert read_record(fs, paths).parts == ["addon:plugin.video.umbrella", "skin", "kodi_settings",
                                            "layout:plugin.video.umbrella"]  # fmt: skip


def test_a_record_of_another_preset_is_replaced(tmp_path):
    fs, paths = at(tmp_path)
    write_record(fs, paths, InstallRecord("other", "Other", "2.0.0", "21.0.0", "21.89.99", ["plugin.video.seren"],
                                          "2026-10-01 09:00:00", complete=True, parts=["skin"]))  # fmt: skip
    write_preset_marker(fs, paths, marker_for({"subtitles"}))
    run_preset_setup(fs, paths, FakePresetOps(), KM, RecordingUI(), Clock())
    rec = read_record(fs, paths)
    assert (rec.build_id, rec.parts, rec.addons) == ("confluence-gr", ["subtitles"], [])


def test_retry_parts_maps_failures():
    assert retry_parts(["install:resource.language.el_gr", "install:skin.confluence", "install:plugin.video.umbrella",
        "setting:kodi_settings:general.addonupdates", "skin:skin.confluence", "layout-missing:plugin.video.umbrella",
        "replace:plugin.video.AliveGR", "repository"], p) == [
        "addon:plugin.video.alivegr", "addon:plugin.video.umbrella", "skin", "language", "kodi_settings",
        "layout:plugin.video.umbrella"]


def test_retry_parts_of_nothing_and_of_giving_up_is_nothing():
    assert retry_parts([], p) == [] and retry_parts(["gave_up", "repository"], p) == []



def test_replaced_addons_names_what_the_replace_steps_remove(tmp_path):
    fs, paths = at(tmp_path)
    put_addon(paths, "alivegr-old", "PLUGIN.VIDEO.ALIVEGR")  # matched by its addon.xml id, ignoring case
    put_addon(paths, "plugin.video.alivegr", "plugin.video.alivegr")  # the preset's own addon: never
    put_addon(paths, "repository.vagval", "plugin.video.AliveGR")  # a protected folder: never
    put_addon(paths, "x", "y")
    ticked = select_parts(p, {"addon:plugin.video.alivegr", "skin"})
    assert replaced_addons(fs, paths.home, ticked) == ["PLUGIN.VIDEO.ALIVEGR"]
    assert replaced_addons(fs, paths.home, select_parts(p, {"skin"})) == []  # AliveGR unticked: no replace step
    ops = FakePresetOps(present={"repository.vagval"}, installable={"plugin.video.alivegr"})
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.alivegr"}))
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert [c for c in ops.enabled_calls if not c[1]] == [("PLUGIN.VIDEO.ALIVEGR", False)]  # the same one, only


def test_replaced_addons_never_names_the_wizard_or_what_it_needs(tmp_path):
    fs, paths = at(tmp_path)
    put_addon(paths, "plugin.program.vagval", "plugin.program.vagval")
    local = preset_from_dict(preset_dict(addons=[
        {"id": "plugin.video.alivegr", "category": "live", "replaces": ["plugin.program.VagVal"]},
    ]))  # fmt: skip
    assert replaced_addons(fs, paths.home, local) == []


def test_replaces_never_remove_the_wizard_or_what_it_needs(tmp_path):
    fs, paths = at(tmp_path)
    wizard = put_addon(paths, "plugin.program.vagval", "plugin.program.vagval")
    in_the_way = put_addon(paths, "repository.vagval", "plugin.video.AliveGR")  # a protected folder name
    local = preset_from_dict(preset_dict(addons=[
        {"id": "plugin.video.alivegr", "category": "live", "replaces": ["plugin.program.VagVal", "plugin.video.AliveGR"]},
    ]))  # fmt: skip
    write_preset_marker(fs, paths, PresetMarker(local.id, local.name, local.version, "on_top",
                                                ["addon:plugin.video.alivegr"],
                                                preset_to_dict(select_parts(local, {"addon:plugin.video.alivegr"}))))
    ops = FakePresetOps(present={"repository.vagval"}, installable={"plugin.video.alivegr"})
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert os.path.exists(os.path.join(wizard, "addon.xml")) and os.path.exists(os.path.join(in_the_way, "addon.xml"))
    assert ops.enabled_calls == [] and r.status == "ready"


def test_a_smart_setup_keeps_the_logins_of_a_ticked_addon_that_did_not_install(tmp_path):
    fs, paths = at(tmp_path)
    local = preset_from_dict(preset_dict(addons=[
        {"id": "plugin.video.seren", "category": "movies", "name": "Seren"},
        {"id": "script.trakt", "category": "tools", "name": "Trakt"},
    ], addon_layouts={}))  # fmt: skip
    ticked = {"addon:plugin.video.seren", "addon:script.trakt"}
    write_json(fs, preset_logins(paths), {"plugin.video.seren": {"trakt.auth": "T"}, "script.trakt": {"user": "u"},
                                          "plugin.video.realdebrid": {"access_token": "A"}})  # not in the preset
    write_preset_marker(fs, paths, PresetMarker(local.id, local.name, local.version, "smart",
                                                [k for k in part_keys(local) if k in ticked],
                                                preset_to_dict(select_parts(local, ticked))))  # fmt: skip
    ops = FakePresetOps(present={"repository.vagval"}, installable={"script.trakt"})  # Seren's install times out
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert r.failures == ["install:plugin.video.seren"]
    assert ops.addon_settings == {("script.trakt", "user"): "u"}
    assert read_json(fs, paths.pending_logins) == {"plugin.video.seren": {"trakt.auth": "T"}}  # for the retry
    assert not os.path.exists(preset_logins(paths))


def test_a_record_merge_keeps_an_earlier_failure_of_the_same_preset(tmp_path):
    fs, paths = at(tmp_path)
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE - {"plugin.video.umbrella"})
    write_preset_marker(fs, paths, marker_for(ALL))
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())  # Umbrella fails
    write_preset_marker(fs, paths, marker_for({"subtitles"}))
    r = run_preset_setup(fs, paths, FakePresetOps(), KM, RecordingUI(), Clock())  # On top, Subtitles only
    assert r.retry == [] and r.status == "ready"
    assert read_record(fs, paths).failed_parts == ["addon:plugin.video.umbrella", "layout:plugin.video.umbrella"]
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.umbrella", "layout:plugin.video.umbrella"}))
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE)
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())  # the retry works
    assert read_record(fs, paths).failed_parts == []


def test_a_record_merge_keeps_parts_failed_earlier_beside_this_runs_failures_in_part_order(tmp_path):
    fs, paths = at(tmp_path)
    write_record(fs, paths, InstallRecord("confluence-gr", "Confluence GR", "1.0.0", "21.0.0", "21.89.99", [],
                                          "2026-10-01 09:00:00", complete=True, parts=["skin", "kodi_settings"],
                                          failed_parts=["kodi_settings"]))  # fmt: skip
    ops = FakePresetOps(rejected_settings={"subtitles.fontsize"})
    write_preset_marker(fs, paths, marker_for({"subtitles"}))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert r.retry == ["subtitles"] and read_record(fs, paths).failed_parts == ["subtitles", "kodi_settings"]
