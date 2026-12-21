"""The preset screens (vagval/kodi/router.py and ui.py) against the fake Kodi: Home, Presets, the checklist, the mode
question, the progress dialogs and the result dialog with its retry.

Every test runs on tests/kodi/conftest.py's preset_env: the catalog at PRESETS_URL holds helpers.preset_dict()
(Confluence GR v1.0.0, Kodi 21), repository.vagval is installed, the skin in use is Confluence, Kodi has every setting
the preset sets, and the home is helpers.make_reset_home's. Addons Kodi reports as installed (JSON-RPC) are only those
in STATE.installed: an InstallAddon of anything else times out (in virtual time) unless a test adds an after_builtin
rule for it.
"""

import json
import os
import shutil
from urllib.parse import parse_qsl, urlsplit

import pytest

import xbmcgui
from fakestate import STATE
from helpers import preset_dict
from vagval import PRESETS_URL
from vagval.core.fs import LocalFS
from vagval.core.installer import InstallOutcome
from vagval.core.record import read_json
from vagval.core.presetrun import SetupResult
from vagval.core.presets import parse_presets, preset_from_dict, preset_to_dict, select_parts
from vagval.core.record import (
    InstallRecord,
    PresetMarker,
    read_preset_marker,
    read_record,
    write_preset_marker,
    write_record,
)
from vagval.core.reset import installed_addons, user_facing
from vagval.kodi import router, ui
from vagval.kodi.router import route

pytestmark = pytest.mark.usefixtures("wizard", "preset_env")

BASE = "plugin://plugin.program.vagval/"
LOCK = (10000, "vagval.firstrun")
CLOSES = "Kodi will close by itself when it finishes. Open Kodi again to finish."  # anywhere but LibreELEC/CoreELEC
CR = "[CR]"
UNREACHABLE = "Can't reach the preset list \u2014 check your connection"
NO_REPOSITORY = "The VagVal repository isn't installed. Install repository.vagval, then open the wizard again."
OFFLINE = "You're offline, so addons can't be installed now."
ON_TOP_SUMMARY = "Nothing you have is removed. The ticked addons are installed and the ticked settings applied."
SMART_SUMMARY = ("A backup is made first. Kodi's library and watched history, favourites, sources and logins stay. "
                 "Ticked addons you already have are installed fresh.")
NOTHING = ["(nothing)"]
SUBTITLES_ROW = "Subtitles: languages and look"
QUESTION_BUTTONS = ["Continue", "Cancel"]
RETRY_BUTTONS = ["Retry what failed", "Close"]
READY = "Preset Confluence GR v1.0.0 is ready"
PARTIAL = "Preset Confluence GR v1.0.0: some parts didn't work"
FINISH_FIRST = "The setup of {name} hasn't finished yet. Use Finish setup first."
BUSY = "The wizard is busy \u2014 wait for it to finish."
ROWS = [
    "[B]Live TV[/B] (whole group)", "    AliveGR", "[B]Movies[/B] (whole group)", "    Umbrella",
    "[B]Subtitles[/B] (whole group)", "    GreekSubs", "Skin: Confluence", "Language: el_gr",
    "Subtitles: languages and look", "Kodi settings (2)", "Settings of Umbrella",
]  # fmt: skip
SUBTITLE_SETTINGS = [
    "subtitles.languages", "subtitles.fontsize", "subtitles.colorpick", "subtitles.tv", "locale.subtitlelanguage",
]  # fmt: skip
EVERY_ROW_BUT_ALIVEGR = [0, 2, 3, 4, 5, 6, 7, 8, 9, 10]


def paths():
    return ui.wizard_paths()


def ITEMS():
    return route([BASE, "1", ""]) or STATE.items


def doc(*presets):
    return json.dumps({"schema": 1, "presets": list(presets)}, ensure_ascii=False).encode("utf-8")


def install_preset(preset_id="confluence-gr"):
    route([BASE, "-1", "?action=preset&id=" + preset_id])


def dialogs(kind):
    return [d for d in STATE.dialogs if d["kind"] == kind]


def checklists():
    """The preset checklist dialogs shown (ui.ChecklistDialog, never Kodi's multiselect fallback)."""
    assert dialogs("multiselect") == []
    return [d for d in dialogs("window") if d["xml"] == "vagval-checklist.xml"]


def messages(kind="ok"):
    return [d["message"] for d in dialogs(kind)]


def infos():
    """The information dialogs shown (ui.show_info, never Kodi's yes/no or ok fallback)."""
    return dialogs("info")


def helpers(count):
    return "+ %d helper addons (libraries, scrapers, artwork)" % count


BUSY_ON, BUSY_OFF = "ActivateWindow(busydialognocancel)", "Dialog.Close(busydialognocancel)"


def busy_builtins():
    return [b for b in STATE.builtins if "busydialognocancel" in b]


def watch_busy(monkeypatch, *names):
    """router.<name> for each name, and ui.show_info, wrapped: each records the busy-dialog builtins run before it."""
    seen = {}
    for owner, name in [(router, n) for n in names] + [(ui, "show_info")]:
        def wrapped(*args, _real=getattr(owner, name), _name=name, **kwargs):
            seen.setdefault(_name, busy_builtins())
            return _real(*args, **kwargs)

        monkeypatch.setattr(owner, name, wrapped)
    return seen


def on_top(left, right, summary=ON_TOP_SUMMARY):
    """The On top question as the info fake records it."""
    return {
        "kind": "info", "xml": "vagval-info.xml", "heading": "On top: Confluence GR", "summary": summary,
        "left_title": "Installs (%d)" % (0 if left == NOTHING else len(left)), "left": left,
        "right_title": "Settings applied", "right": right, "buttons": QUESTION_BUTTONS, "focus": 201,
    }  # fmt: skip


def result_shown(heading, installed, failed=(), summary="", buttons=("Close",)):
    """A setup's result as the info fake records it."""
    return {
        "kind": "info", "xml": "vagval-info.xml", "heading": heading, "summary": summary,
        "left_title": "Installed (%d)" % len(installed), "left": list(installed) or NOTHING,
        "right_title": "Didn't work (%d)" % len(failed) if failed else "", "right": list(failed),
        "buttons": list(buttons), "focus": 201,
    }  # fmt: skip


def params_of(url):
    return dict(parse_qsl(urlsplit(url).query))


def set_ids():
    return [r["params"]["setting"] for r in STATE.jsonrpc if r["method"] == "Settings.SetSettingValue"]


def installs():
    return [b for b in STATE.builtins if b.startswith("InstallAddon(")]


def updates(events):
    return [args for event, args in events if event == "update"]


def offline_with_a_cached_catalog(fakes):
    """The network is down; the catalog fetched last time is in the wizard's cache."""
    fakes.opener.fail(PRESETS_URL)
    cache = os.path.join(paths().cache, "presets.json")
    os.makedirs(os.path.dirname(cache))
    with open(cache, "wb") as fh:
        fh.write(doc(preset_dict()))


def write_rec(version="1.0.0", failed_parts=(), parts=("subtitles",)):
    write_record(LocalFS(), paths(), InstallRecord(
        build_id="confluence-gr", name="Confluence GR", version=version, kodi_min="21.0.0", kodi_max="21.89.99",
        addons=[], installed_at="2026-12-19 10:00:00", complete=True, parts=list(parts),
        failed_parts=list(failed_parts),
    ))  # fmt: skip


# ---- home ------------------------------------------------------------------------------------------


def test_home_lists_presets_dns_backup_maintenance_about_then_full_reset_last(fakes):
    items = ITEMS()
    assert items[:5] == ["Presets", "DNS check", "Backup / Restore", "Maintenance", "About"]
    assert items[-2:] == ["\u2014" * 12, "[COLOR red]FULL reset (keeps only the repo and the wizard)[/COLOR]"]
    assert fakes.opener.requests == []  # nothing installed: no catalog to compare with


def test_home_shows_the_installed_preset_and_its_update(fakes):
    write_rec()
    fakes.opener.serve(PRESETS_URL, doc(preset_dict(version="1.0.1")))
    assert ITEMS()[:2] == ["Installed preset: Confluence GR v1.0.0", "Preset Confluence GR has updates (v1.0.1)"]
    assert "action=preset" in fakes.listing[1]["url"] and "id=confluence-gr" in fakes.listing[1]["url"]
    assert fakes.listing[1]["folder"] is False and params_of(fakes.listing[0]["url"]) == {"action": "noop"}


def test_home_offers_no_update_when_the_catalog_has_the_same_version(fakes):
    write_rec()
    assert ITEMS()[:2] == ["Installed preset: Confluence GR v1.0.0", "Presets"]


def test_home_fetches_the_catalog_with_a_short_timeout(fakes):
    write_rec()
    ITEMS()
    assert fakes.opener_timeouts == [5]  # never the 30 s default: Home must not hang on a stuck network
    route([BASE, "1", "?action=presets"])
    assert fakes.opener_timeouts == [5, None]  # the Presets screen keeps the normal opener


def test_home_uses_the_cached_catalog_when_the_fetch_times_out(fakes):
    write_rec()
    fakes.opener.fail(PRESETS_URL, TimeoutError("timed out"))
    cache = os.path.join(paths().cache, "presets.json")
    os.makedirs(os.path.dirname(cache))
    with open(cache, "wb") as fh:
        fh.write(doc(preset_dict(version="1.0.1")))
    assert ITEMS()[:2] == ["Installed preset: Confluence GR v1.0.0", "Preset Confluence GR has updates (v1.0.1)"]


def test_home_offers_retry_when_parts_failed(fakes):
    write_rec(failed_parts=["addon:plugin.video.umbrella"])
    assert ITEMS()[:3] == ["Installed preset: Confluence GR v1.0.0", "Retry what failed in Confluence GR", "Presets"]
    assert params_of(fakes.listing[1]["url"]) == {"action": "retry", "id": "confluence-gr"}


def test_home_offers_no_retry_for_parts_the_catalog_dropped(fakes):
    write_rec(failed_parts=["addon:plugin.video.gone"])  # the owner took that addon out of the preset
    assert ITEMS()[:2] == ["Installed preset: Confluence GR v1.0.0", "Presets"]


def test_home_offers_no_retry_for_a_preset_that_left_the_catalog(fakes):
    write_rec(failed_parts=["subtitles"])
    fakes.opener.serve(PRESETS_URL, doc(preset_dict(id="another-preset")))
    assert ITEMS()[:2] == ["Installed preset: Confluence GR v1.0.0", "Presets"]


# ---- the presets screen ----------------------------------------------------------------------------


def test_presets_screen_lists_presets_for_this_kodi(fakes):
    route([BASE, "1", "?action=presets"])
    assert fakes.items == ["Confluence GR v1.0.0"]
    assert fakes.listing[0]["plot"] == "Confluence, Greek subtitles, Umbrella"
    assert params_of(fakes.listing[0]["url"]) == {"action": "preset", "id": "confluence-gr"}
    with open(os.path.join(paths().cache, "presets.json"), "rb") as fh:  # kept for offline use
        assert [p.id for p in parse_presets(fh.read())[0]] == ["confluence-gr"]


def test_presets_screen_names_the_kodi_versions_that_have_presets(fakes):
    fakes.kodi_version("20.2.0")
    route([BASE, "1", "?action=presets"])
    assert fakes.items == ["No presets for Kodi 20 yet. There are presets for Kodi 21."]


def test_presets_screen_says_there_are_no_presets_yet(fakes):
    fakes.opener.serve(PRESETS_URL, doc())
    route([BASE, "1", "?action=presets"])
    assert fakes.items == ["No presets yet."]


def test_presets_screen_unreachable_without_cache_or_bundle(fakes, monkeypatch, tmp_path):
    del fakes.opener.routes[PRESETS_URL]
    monkeypatch.setattr(ui, "BUNDLED_PRESETS", str(tmp_path / "missing.json"))
    route([BASE, "1", "?action=presets"])
    assert fakes.items == [UNREACHABLE]
    assert any("preset list" in line for level, line in fakes.log_records if level == 2)  # xbmc.LOGWARNING


def test_presets_screen_uses_the_bundled_list_when_pages_has_none_yet(fakes, monkeypatch, tmp_path):
    fakes.opener.serve(PRESETS_URL, b"Not Found", status=404)
    bundled = tmp_path / "presets.json"
    bundled.write_bytes(doc(preset_dict()))
    monkeypatch.setattr(ui, "BUNDLED_PRESETS", str(bundled))
    route([BASE, "1", "?action=presets"])
    assert fakes.items == ["Confluence GR v1.0.0"]


def test_a_bad_preset_in_the_catalog_is_logged_and_left_out(fakes):
    fakes.opener.serve(PRESETS_URL, doc(preset_dict(), preset_dict(id="Bad Id")))
    route([BASE, "1", "?action=presets"])
    assert fakes.items == ["Confluence GR v1.0.0"]
    assert any("Bad Id" in line for level, line in fakes.log_records if level == 2)


# ---- the checklist and the mode question -------------------------------------------------------------


def test_checklist_starts_all_ticked_with_category_rows(fakes):
    fakes.multiselect_answer = None
    install_preset()
    d = checklists()[0]
    assert d["heading"] == "Untick what you don't want" and d["options"] == ROWS
    assert d["preselect"] == list(range(11)) and not os.path.exists(paths().preset_marker)
    assert dialogs("select") == [] and LOCK not in fakes.window_props


def test_nothing_ticked_says_so(fakes):
    fakes.multiselect_answer = []
    install_preset()
    assert fakes.dialogs[-1]["message"] == "Nothing is ticked."


def test_a_category_row_without_its_addons_is_nothing_ticked(fakes):
    fakes.multiselect_answer = [0]
    install_preset()
    assert fakes.dialogs[-1]["message"] == "Nothing is ticked." and dialogs("select") == []


def test_the_checklist_dialogs_ticks_choose_what_on_top_applies(fakes):
    """Clicks in the checklist dialog: the three category rows (each unticks its addon rows), Skin, Language, Kodi
    settings and Umbrella's settings; then OK. Only Subtitles is left, so On top applies only subtitle settings."""
    fakes.window_clicks = [("click", 100, row) for row in (0, 2, 4, 6, 7, 9, 10)] + [("click", 201, None)]
    fakes.select_answers = [0]
    fakes.yesno_answers([True])
    fakes.yesno_answer = False  # never a retry
    install_preset()
    assert len(checklists()) == 1
    assert infos()[0] == on_top(NOTHING, [SUBTITLES_ROW]) and set_ids() == SUBTITLE_SETTINGS and installs() == []
    assert read_record(LocalFS(), paths()).parts == ["subtitles"]


def test_an_addon_unticked_in_the_checklist_dialog_stays_on_a_smart_reset(fakes):
    """A click on AliveGR's row unticks it (and the Live TV row, whose only addon it is): the smart reset keeps it
    and removes the rest, Umbrella among them."""
    fakes.window_clicks = [("click", 100, 1), ("click", 201, None)]
    fakes.select_answers = [1]
    fakes.yesno_answers([False])
    install_preset()
    (question,) = infos()
    assert "plugin.video.umbrella" in question["left"]
    assert (question["right_title"], question["right"]) == ("Stays (4)", ["plugin.video.alivegr", helpers(3)])


def test_back_in_the_checklist_dialog_stops_the_preset(fakes):
    fakes.window_clicks = [("action", 92)]
    install_preset()
    assert len(checklists()) == 1 and dialogs("select") == [] and messages() == []
    assert not os.path.exists(paths().preset_marker) and LOCK not in fakes.window_props


def test_the_mode_question_offers_on_top_and_smart_reset(fakes):
    fakes.multiselect_answer = [8]  # select_answers is empty: the question is cancelled
    install_preset()
    (question,) = dialogs("select")
    assert question["heading"] == "How to install"
    assert question["options"] == [
        "On top: keep everything, add the ticked parts", "Smart reset: start clean, keep what you didn't tick",
    ]  # fmt: skip
    assert infos() == [] and set_ids() == [] and not os.path.exists(paths().preset_marker)


def test_a_preset_that_left_the_catalog(fakes):
    install_preset("gone-preset")
    assert messages() == ["That preset isn't in the list any more."] and checklists() == []


def test_a_preset_for_another_kodi_is_refused_before_the_checklist(fakes):
    fakes.kodi_version("20.2.0")
    install_preset()
    assert messages() == ["This preset isn't made for your Kodi version."] and checklists() == []


def test_presets_unreachable_when_a_preset_is_clicked(fakes, monkeypatch, tmp_path):
    del fakes.opener.routes[PRESETS_URL]
    monkeypatch.setattr(ui, "BUNDLED_PRESETS", str(tmp_path / "missing.json"))
    install_preset()
    assert messages() == [UNREACHABLE] and checklists() == []


# ---- on top ----------------------------------------------------------------------------------------


def test_on_top_subtitles_only_applies_only_subtitle_settings(fakes):
    fakes.multiselect_answer = [8]
    fakes.select_answers = [0]
    fakes.yesno_answers([True])
    install_preset()
    assert infos()[0] == on_top(NOTHING, [SUBTITLES_ROW])
    assert set_ids() == SUBTITLE_SETTINGS
    assert fakes.opener_timeouts == [None]  # the preset flow keeps the normal opener
    assert not installs() and not fakes.force_closed
    assert infos()[1:] == [result_shown(READY, [])] and fakes.dialogs[-1] == infos()[1]  # nothing was installed
    assert fakes.kodi_settings["subtitles.languages"] == ["Greek", "English"]
    assert fakes.kodi_settings["subtitles.fontsize"] == 44
    assert read_record(LocalFS(), paths()).parts == ["subtitles"] and not os.path.exists(paths().preset_marker)
    assert LOCK not in fakes.window_props


def test_on_top_settings_only_still_run_offline(fakes):
    offline_with_a_cached_catalog(fakes)
    fakes.multiselect_answer = [8]
    fakes.select_answers = [0]
    fakes.yesno_answers([True])
    install_preset()
    assert set_ids() == SUBTITLE_SETTINGS and OFFLINE not in messages()


def put_old_alivegr(fakes):
    """Build_21's plugin.video.AliveGR in place of the new plugin.video.alivegr (one folder on a case-insensitive
    disk)."""
    addons = os.path.join(fakes.home, "addons")
    for name in os.listdir(addons):
        if name.lower() == "plugin.video.alivegr":
            shutil.rmtree(os.path.join(addons, name))
    os.makedirs(os.path.join(addons, "plugin.video.AliveGR"))
    with open(os.path.join(addons, "plugin.video.AliveGR", "addon.xml"), "wb") as fh:
        fh.write(b'<addon id="plugin.video.AliveGR" version="1.0.0" name="AliveGR" provider-name="x" />')


def test_on_top_names_the_old_addons_a_ticked_addon_replaces(fakes):
    put_old_alivegr(fakes)
    fakes.multiselect_answer = [0, 1]  # the Live TV group: AliveGR, which replaces plugin.video.AliveGR
    fakes.select_answers = [0]
    fakes.yesno_answers([False])
    install_preset()
    assert infos() == [on_top(["AliveGR"], NOTHING, summary=(
        "The ticked addons are installed and the ticked settings applied. These old addons are replaced by their new "
        "versions: plugin.video.AliveGR."))]  # fmt: skip


def test_on_top_says_nothing_is_removed_when_nothing_is_replaced(fakes):
    fakes.multiselect_answer = [0, 1]  # the new plugin.video.alivegr is installed already: it is never replaced
    fakes.select_answers = [0]
    fakes.yesno_answers([False])
    install_preset()
    assert infos() == [on_top(["AliveGR"], NOTHING)]


def test_on_top_names_no_replacement_for_an_unticked_addon(fakes):
    put_old_alivegr(fakes)
    fakes.multiselect_answer = [8]
    fakes.select_answers = [0]
    fakes.yesno_answers([False])
    install_preset()
    assert infos() == [on_top(NOTHING, [SUBTITLES_ROW])]


def test_on_top_that_installs_nothing_says_it_applies_the_ticked_settings(fakes):  # M8
    fakes.multiselect_answer = [8, 9]  # Subtitles and Kodi settings
    fakes.select_answers = [0]
    fakes.yesno_answers([True])
    install_preset()
    assert infos()[0] == on_top(NOTHING, [SUBTITLES_ROW, "Kodi settings (2)"]) and installs() == []
    assert fakes.dialogs[-1]["heading"] == READY


def english_preset_offline(fakes):
    """The catalog's preset sets English, which comes with Kodi (resource.language.en_gb, installed); the network is
    down (the catalog fetched last time is cached) and repository.vagval is not installed."""
    english = preset_dict(language={"locale.language": "resource.language.en_gb", "locale.country": "Greece"})
    fakes.opener.fail(PRESETS_URL)
    cache = os.path.join(paths().cache, "presets.json")
    os.makedirs(os.path.dirname(cache))
    with open(cache, "wb") as fh:
        fh.write(doc(english))
    fakes.installed["resource.language.en_gb"] = True
    del fakes.installed["repository.vagval"]


def test_the_bundled_english_is_no_install_and_needs_neither_network_nor_repository(fakes):  # M8
    english_preset_offline(fakes)
    fakes.multiselect_answer = [7]  # Language: en_gb
    fakes.select_answers = [0]
    fakes.yesno_answers([True])
    install_preset()
    assert infos()[0] == on_top(NOTHING, ["Language: en_gb"]) and messages() == []  # neither OFFLINE nor NO_REPOSITORY
    assert installs() == [] and set_ids() == ["locale.language", "locale.country"]
    result = fakes.dialogs[-1]
    assert (result["kind"], result["heading"]) == ("info", READY)


def test_the_bundled_english_beside_an_addon_still_needs_the_network(fakes):  # M8
    english_preset_offline(fakes)
    fakes.multiselect_answer = [2, 3, 7]  # Umbrella and Language
    fakes.select_answers = [0]
    install_preset()
    assert messages() == [OFFLINE] and infos() == []


def test_on_top_lists_what_installed_first_and_shows_each_step(fakes):
    fakes.after_builtin("InstallAddon(service.subtitles.greeksubs)", then_has_addon=True)
    fakes.multiselect_answer = [4, 5]  # the Subtitles group: GreekSubs
    fakes.select_answers = [0]
    fakes.yesno_answers([True])
    install_preset()
    assert infos()[0] == on_top(["GreekSubs"], NOTHING)
    assert installs() == ["InstallAddon(service.subtitles.greeksubs)"]
    assert fakes.dialogs[-1] == infos()[1] == result_shown(READY, ["GreekSubs"])
    steps = updates(fakes.progress)
    assert (0, "Checking the VagVal repository\u2026") in steps and (50, "Installing GreekSubs (2/2)\u2026") in steps
    assert fakes.progress[-1] == ("close", ())


def test_an_addon_kodis_repositories_do_not_have_fails_without_waiting(fakes):
    """I2: Kodi says which addons it can install (Addons.GetAddons); one its repositories do not have fails at once,
    in virtual time, instead of after the install timeout, and is offered for a retry like one that timed out."""
    fakes.repo_addons = {"service.subtitles.greeksubs"}  # Umbrella is not among them
    fakes.multiselect_answer = [2, 3]  # the Movies header and Umbrella's row
    fakes.select_answers = [0]
    fakes.yesno_answers([True, False])  # Continue; no retry now
    install_preset()
    assert installs() == [] and sum(fakes.waits) == 70  # settle time and the one 60 s re-query wait, never the 300 s install wait
    assert infos()[-1] == result_shown(PARTIAL, [], ["Umbrella"], buttons=RETRY_BUTTONS)
    assert read_record(LocalFS(), paths()).failed_parts == ["addon:plugin.video.umbrella"]


def test_an_addon_kodis_repositories_have_is_installed(fakes):
    fakes.repo_addons = {"plugin.video.umbrella"}
    fakes.after_builtin("InstallAddon(plugin.video.umbrella)", then_has_addon=True, after=2.0)
    fakes.multiselect_answer = [2, 3]
    fakes.select_answers = [0]
    fakes.yesno_answers([True])
    install_preset()
    assert installs() == ["InstallAddon(plugin.video.umbrella)"] and sum(fakes.waits) < 60
    assert fakes.dialogs[-1]["heading"] == "Preset Confluence GR v1.0.0 is ready"


def test_an_install_is_waited_for_when_kodi_does_not_say_what_it_can_install(fakes):
    fakes.multiselect_answer = [2, 3]  # Addons.GetAddons answers an error (the fake's default)
    fakes.select_answers = [0]
    fakes.yesno_answers([True, False])
    install_preset()
    assert installs() == ["InstallAddon(plugin.video.umbrella)"] and sum(fakes.waits) >= 300


def test_failed_parts_are_offered_again_and_retried(fakes):
    fakes.multiselect_answer = [2, 3]  # the Movies header and Umbrella's row
    fakes.select_answers = [0]
    fakes.yesno_answers([True, True, False])  # Continue; retry now; not a second time
    install_preset()
    assert fakes.builtins.count("InstallAddon(plugin.video.umbrella)") == 2
    assert infos()[1:] == [result_shown(PARTIAL, [], ["Umbrella"], buttons=RETRY_BUTTONS)] * 2
    assert read_record(LocalFS(), paths()).failed_parts == ["addon:plugin.video.umbrella"]
    assert LOCK not in fakes.window_props


# ---- smart reset -----------------------------------------------------------------------------------


def test_smart_reset_question_names_what_goes_and_what_stays(fakes):
    """The addons a user knows by name (Seren's addon.xml names it; the fixture's others have only their id), the
    helpers (modules, resources, the language) only counted; Cancel has the focus."""
    fakes.multiselect_answer = EVERY_ROW_BUT_ALIVEGR
    fakes.select_answers = [1]
    fakes.yesno_answers([False])
    install_preset()
    assert infos() == [{
        "kind": "info", "xml": "vagval-info.xml", "heading": "Smart reset: Confluence GR",
        "summary": SMART_SUMMARY + CR + CLOSES,
        "left_title": "Removed (7)", "left": ["plugin.video.umbrella", "Seren", "skin.confluence", helpers(4)],
        "right_title": "Stays (4)", "right": ["plugin.video.alivegr", helpers(3)],
        "buttons": QUESTION_BUTTONS, "focus": 202,
    }]  # fmt: skip
    assert messages("yesno") == [] and messages() == []
    assert os.path.isdir(os.path.join(fakes.home, "addons", "plugin.video.umbrella"))
    assert not os.path.exists(paths().preset_marker) and not fakes.force_closed


def test_smart_reset_question_when_nothing_of_the_users_is_kept(fakes):
    fakes.multiselect_answer = list(range(11))
    fakes.select_answers = [1]
    fakes.yesno_answers([False])
    install_preset()
    (question,) = infos()
    assert question["left_title"] == "Removed (11)"
    assert question["left"] == ["plugin.video.alivegr", "plugin.video.umbrella", "Seren", "skin.confluence", helpers(7)]
    assert (question["right_title"], question["right"]) == ("Stays (0)", NOTHING)


def test_smart_reset_question_lists_every_removed_addon_by_its_plain_name(fakes):
    """No list is cut short: the column scrolls. An addon.xml name loses its Kodi formatting."""
    for n in range(15):
        folder = os.path.join(fakes.home, "addons", "plugin.video.x%02d" % n)
        os.makedirs(folder)
        with open(os.path.join(folder, "addon.xml"), "wb") as fh:
            fh.write(b'<addon id="plugin.video.x%02d" name="[COLOR gold]Extra %02d[/COLOR]" version="1" />' % (n, n))
    fakes.multiselect_answer = list(range(11))
    fakes.select_answers = [1]
    fakes.yesno_answers([False])
    install_preset()
    (question,) = infos()
    extras = ["Extra %02d" % n for n in range(15)]
    assert question["left_title"] == "Removed (26)"
    assert question["left"] == extras + ["plugin.video.alivegr", "plugin.video.umbrella", "Seren", "skin.confluence",
                                         helpers(7)]


def test_smart_reset_question_counts_language_resources_as_helpers(fakes):
    for n in range(15):  # with Language unticked, every installed language resource stays
        folder = os.path.join(fakes.home, "addons", "resource.language.x%02d" % n)
        os.makedirs(folder)
        with open(os.path.join(folder, "addon.xml"), "wb") as fh:
            fh.write(b'<addon id="resource.language.x%02d" version="1.0.0" />' % n)
    fakes.multiselect_answer = [0, 1, 2, 3, 4, 5, 6, 8, 9, 10]  # every row but Language
    fakes.select_answers = [1]
    fakes.yesno_answers([False])
    install_preset()
    (question,) = infos()
    assert (question["right_title"], question["right"]) == ("Stays (16)", [helpers(16)])


@pytest.mark.parametrize("mode", [0, 1])  # On top, Smart reset
def test_back_at_the_question_changes_nothing(fakes, monkeypatch, mode):
    monkeypatch.setattr(router, "start_preset", lambda *args: pytest.fail("Phase A after Back"))
    fakes.window_clicks = [("click", 201, None), ("action", 92)]  # OK in the checklist, then Back at the question
    fakes.select_answers = [mode]
    install_preset()
    assert len(checklists()) == 1 and len(infos()) == 1 and infos()[0]["heading"].startswith(("On top", "Smart"))
    assert set_ids() == [] and not installs() and not os.path.exists(paths().preset_marker)
    assert not fakes.force_closed and LOCK not in fakes.window_props


def test_the_smart_reset_preview_runs_behind_kodis_busy_dialog(fakes, monkeypatch):
    """Reading the installed addons can take a while on a slow box: Kodi's busy dialog shows meanwhile, and it is
    closed before the question opens."""
    seen = watch_busy(monkeypatch, "installed_addons", "smart_preview")
    fakes.multiselect_answer = EVERY_ROW_BUT_ALIVEGR
    fakes.select_answers = [1]
    fakes.yesno_answers([False])
    install_preset()
    assert seen == {"installed_addons": [BUSY_ON], "smart_preview": [BUSY_ON], "show_info": [BUSY_ON, BUSY_OFF]}
    assert busy_builtins() == [BUSY_ON, BUSY_OFF]


def test_the_busy_dialog_closes_when_the_smart_reset_preview_fails(fakes, monkeypatch):
    def broken(*args):
        raise OSError("addons folder unreadable")

    monkeypatch.setattr(router, "installed_addons", broken)
    fakes.multiselect_answer = EVERY_ROW_BUT_ALIVEGR
    fakes.select_answers = [1]
    install_preset()
    assert busy_builtins() == [BUSY_ON, BUSY_OFF] and infos() == []
    assert messages() == ["Something went wrong. The details are in the Kodi log."]


def test_on_top_needs_no_busy_dialog(fakes):
    fakes.multiselect_answer = [8]
    fakes.select_answers = [0]
    fakes.yesno_answers([False])
    install_preset()
    assert len(infos()) == 1 and busy_builtins() == []


def test_smart_reset_question_lists_exactly_what_the_reset_removes(fakes, monkeypatch):
    outcomes = []
    real = router.start_preset
    monkeypatch.setattr(router, "start_preset", lambda *args: outcomes.append(real(*args)) or outcomes[-1])
    before = installed_addons(LocalFS(), fakes.home)
    fakes.multiselect_answer = EVERY_ROW_BUT_ALIVEGR
    fakes.select_answers = [1]
    fakes.yesno_answers([True])
    install_preset()
    (question,) = infos()
    removed = [before[addon_id.lower()] for addon_id in outcomes[0].report.removed_addons]
    shown = sorted((info.label for info in removed if user_facing(info.addon_id)), key=str.lower)
    assert outcomes[0].ok and question["left_title"] == "Removed (%d)" % len(removed) == "Removed (7)"
    assert question["left"] == shown + [helpers(len(removed) - len(shown))]


def test_smart_reset_closes_kodi_after_phase_a(fakes):
    fakes.multiselect_answer = EVERY_ROW_BUT_ALIVEGR
    fakes.select_answers = [1]
    fakes.yesno_answers([True])
    install_preset()
    assert fakes.force_closed and messages() == []  # Kodi closes at once, with no dialog
    marker = read_preset_marker(LocalFS(), paths())
    assert marker.applied_at != "" and marker.mode == "smart" and "addon:plugin.video.alivegr" not in marker.parts
    assert [n for n in os.listdir(paths().backups) if n.startswith("auto-") and n.endswith(".zip")]
    assert not os.path.isdir(os.path.join(fakes.home, "addons", "plugin.video.umbrella"))
    assert os.path.isdir(os.path.join(fakes.home, "addons", "plugin.video.alivegr"))  # unticked: kept
    assert (0, "Removing addons\u2026") in updates(fakes.progress)  # the reset stage of the progress dialog
    assert set_ids() == [] and not installs()  # Phase B runs at the next start
    assert LOCK not in fakes.window_props


def test_smart_reset_empties_kodis_temp_folder(fakes):
    fakes.multiselect_answer = EVERY_ROW_BUT_ALIVEGR
    fakes.select_answers = [1]
    fakes.yesno_answers([True])
    install_preset()
    assert fakes.force_closed
    assert not os.path.exists(os.path.join(fakes.temp, "cache.tmp"))
    assert os.path.exists(os.path.join(fakes.temp, "kodi.log"))


def test_a_failed_smart_reset_says_why_and_kodi_stays_open(fakes, monkeypatch):
    monkeypatch.setattr(router, "start_preset", lambda *args: InstallOutcome(False, "no_space", "900 MB needed"))
    fakes.multiselect_answer = EVERY_ROW_BUT_ALIVEGR
    fakes.select_answers = [1]
    fakes.yesno_answers([True])
    install_preset()
    assert messages() == ["There isn't enough free space for the backup." + CR + "900 MB needed"]
    assert not fakes.force_closed and LOCK not in fakes.window_props


# ---- what refuses an install -------------------------------------------------------------------------


def test_without_the_repository_installs_are_refused(fakes):
    del fakes.installed["repository.vagval"]
    fakes.multiselect_answer = [2, 3]
    fakes.select_answers = [0]
    install_preset()
    assert fakes.dialogs[-1]["message"] == NO_REPOSITORY
    assert infos() == [] and not os.path.exists(paths().preset_marker) and not installs()


def test_offline_installs_are_refused(fakes):
    offline_with_a_cached_catalog(fakes)
    fakes.multiselect_answer = [2, 3]
    fakes.select_answers = [0]
    install_preset()
    assert fakes.dialogs[-1]["message"] == OFFLINE
    assert infos() == [] and not os.path.exists(paths().preset_marker) and not installs()


def test_a_second_install_waits_for_the_first(fakes):
    fakes.window_props[LOCK] = "install"
    install_preset()
    assert fakes.dialogs[-1]["message"] == BUSY and checklists() == []
    assert fakes.opener.requests == [] and fakes.window_props[LOCK] == "install"


def test_the_install_holds_the_lock_while_it_runs(fakes, monkeypatch):
    seen = []

    def start(*args):
        seen.append(STATE.window_props.get(LOCK))
        return InstallOutcome(False, "save_failed", "disk full")

    monkeypatch.setattr(router, "start_preset", start)
    fakes.multiselect_answer = [8]
    fakes.select_answers = [0]
    fakes.yesno_answers([True])
    install_preset()
    assert seen == ["install"] and LOCK not in fakes.window_props
    assert messages() == ["The wizard couldn't save its own data, so nothing was changed." + CR + "disk full"]


# ---- the retry action ------------------------------------------------------------------------------


def test_retry_runs_the_failed_parts_the_catalog_still_has(fakes):
    write_rec(failed_parts=["addon:plugin.video.gone", "subtitles"])
    route([BASE, "-1", "?action=retry&id=confluence-gr"])
    assert set_ids() == SUBTITLE_SETTINGS and not installs()
    assert fakes.dialogs == [result_shown(READY, [])]  # no question first: a retry runs On top
    assert read_record(LocalFS(), paths()).failed_parts == []  # the part the catalog dropped is forgotten too
    assert LOCK not in fakes.window_props


def test_retry_holds_the_lock(fakes, monkeypatch):
    write_rec(failed_parts=["subtitles"])
    seen = []

    def start(*args):
        seen.append(STATE.window_props.get(LOCK))
        return InstallOutcome(False, "save_failed")

    monkeypatch.setattr(router, "start_preset", start)
    route([BASE, "-1", "?action=retry&id=confluence-gr"])
    assert seen == ["install"] and LOCK not in fakes.window_props


def test_retry_waits_for_another_install(fakes):
    write_rec(failed_parts=["subtitles"])
    fakes.window_props[LOCK] = "install"
    route([BASE, "-1", "?action=retry&id=confluence-gr"])
    assert messages() == [BUSY] and set_ids() == [] and fakes.window_props[LOCK] == "install"


def test_retry_with_nothing_left_to_retry_forgets_the_dropped_parts_and_refreshes_home(fakes):
    write_rec(failed_parts=["addon:plugin.video.gone"])
    route([BASE, "-1", "?action=retry&id=confluence-gr"])
    assert set_ids() == [] and fakes.dialogs == [] and "Container.Refresh" in fakes.builtins
    assert read_record(LocalFS(), paths()).failed_parts == []
    STATE.plugin_calls.clear()
    assert "Retry what failed in Confluence GR" not in ITEMS()


def test_retry_of_addons_while_offline_is_refused(fakes):
    write_rec(failed_parts=["addon:plugin.video.umbrella"])
    offline_with_a_cached_catalog(fakes)
    route([BASE, "-1", "?action=retry&id=confluence-gr"])
    assert messages() == [OFFLINE] and not installs()


# ---- the result dialog -----------------------------------------------------------------------------

LABELS = {
    "resource.language.el_gr": "resource.language.el_gr", "skin.confluence": "skin.confluence",
    "plugin.video.alivegr": "AliveGR", "plugin.video.umbrella": "Umbrella", "service.subtitles.greeksubs": "GreekSubs",
}  # fmt: skip
HINT = "Open Umbrella \u2192 Settings \u2192 Accounts to sign in to Real-Debrid"


def result(status="partial", installed=(), failures=(), hints=(), retry=(), notes=()):
    return SetupResult(status, "Confluence GR", "1.0.0", list(installed), list(failures), list(hints), list(retry),
                       dict(LABELS), list(notes))  # fmt: skip


def test_the_result_names_what_worked_what_did_not_and_how_to_sign_in(fakes):
    fakes.yesno_answers([False])
    answer = ui.show_setup_result(result(
        installed=["service.subtitles.greeksubs", "plugin.video.umbrella"],
        failures=["install:plugin.video.alivegr", "install:resource.language.el_gr", "replace:plugin.video.AliveGR",
                  "layout-missing:plugin.video.alivegr", "setting:subtitles:subtitles.fontsize",
                  "setting:kodi_settings:general.addonupdates", "skin:skin.confluence", "repository"],
        hints=[("Umbrella", HINT)],
        retry=["addon:plugin.video.alivegr", "skin"],
        notes=["layout-file:plugin.video.umbrella:sources.timeout"],
    ))  # fmt: skip
    assert answer is False
    assert fakes.dialogs == [result_shown(
        PARTIAL, ["GreekSubs", "Umbrella"],
        ["AliveGR", "Language: el_gr", "Old plugin.video.AliveGR (not removed)", "Settings of AliveGR",
         "Kodi settings (2)", "Skin: Confluence"],
        summary="To sign in:" + CR + "Umbrella: " + HINT, buttons=RETRY_BUTTONS,
    )]  # fmt: skip
    logged = [line for level, line in fakes.log_records]
    for entry in (" failed: repository", " failed: install:plugin.video.alivegr",
                  " failed: setting:subtitles:subtitles.fontsize",
                  " failed: setting:kodi_settings:general.addonupdates",
                  ": layout-file:plugin.video.umbrella:sources.timeout"):  # fmt: skip
        assert any(line.endswith("Confluence GR v1.0.0" + entry) for line in logged)


def test_the_result_names_the_installed_skin_and_language_as_the_checklist_does(fakes):
    shown = result("ready", installed=["resource.language.el_gr", "skin.confluence", "plugin.video.umbrella"])
    assert ui.show_setup_result(shown) is False
    assert fakes.dialogs == [result_shown(READY, ["Language: el_gr", "Skin: Confluence", "Umbrella"])]


def test_a_skin_that_neither_installed_nor_switched_is_one_item(fakes):
    shown = result(failures=["install:skin.confluence", "skin:skin.confluence"], retry=["skin"])
    fakes.yesno_answers([False])
    ui.show_setup_result(shown)
    assert infos()[0]["right"] == ["Skin: Confluence"] and infos()[0]["right_title"] == "Didn't work (1)"


def test_a_yes_to_the_retry_question_is_returned(fakes):
    fakes.yesno_answers([True])
    assert ui.show_setup_result(result(failures=["install:plugin.video.umbrella"],
                                       retry=["addon:plugin.video.umbrella"])) is True  # fmt: skip


def test_a_result_without_anything_to_retry_has_only_close(fakes):
    fakes.yesno_answers([True])
    ready = result("ready", installed=["plugin.video.umbrella"], hints=[("Umbrella", HINT)])
    assert ui.show_setup_result(ready) is False
    assert fakes.dialogs == [result_shown(READY, ["Umbrella"], summary="To sign in:" + CR + "Umbrella: " + HINT)]
    assert fakes.next_yesno() is True  # Close takes no yes/no answer


GAVE_UP = "Setup didn't finish after 3 tries. Open the wizard and install the preset again."


def test_a_setup_that_was_given_up(fakes):
    assert ui.show_setup_result(result("gave_up", failures=["gave_up"])) is False
    assert fakes.dialogs == [result_shown("VAGVAL Wizard", [], summary=GAVE_UP)]


def test_a_given_up_setup_with_parts_to_retry_asks(fakes):
    fakes.yesno_answers([True])
    assert ui.show_setup_result(result("gave_up", failures=["gave_up"], retry=["subtitles"])) is True
    assert fakes.dialogs == [result_shown("VAGVAL Wizard", [], summary=GAVE_UP, buttons=RETRY_BUTTONS)]


def test_a_result_the_user_closes_with_back_retries_nothing(fakes):
    fakes.window_clicks = [("action", 92)]
    assert ui.show_setup_result(result(failures=["install:plugin.video.umbrella"],
                                       retry=["addon:plugin.video.umbrella"])) is False  # fmt: skip


def test_an_aborted_setup_shows_nothing(fakes):
    assert ui.show_setup_result(result("aborted", retry=["subtitles"])) is False and fakes.dialogs == []


# ---- the progress dialogs of a setup -----------------------------------------------------------------


def run_steps(setup_ui):
    for step in (("repository", "repository.vagval", 0, 8), ("replace", "plugin.video.AliveGR", 1, 8),
                 ("install", "Umbrella", 2, 8), ("settings", "subtitles", 3, 8), ("skin", "skin.confluence", 4, 8),
                 ("layout", "Umbrella", 5, 8), ("logins", "", 6, 8), ("something_new", "x", 7, 8)):  # fmt: skip
        setup_ui.step(*step)
    setup_ui.close()


STEP_TEXTS = [
    (0, "Checking the VagVal repository\u2026"), (12, "Removing plugin.video.AliveGR\u2026"),
    (25, "Installing Umbrella (3/8)\u2026"), (37, "Applying Kodi settings\u2026"),
    (50, "Switching to skin Confluence\u2026"), (62, "Applying the settings of Umbrella\u2026"),
    (75, "Restoring logins\u2026"), (87, "Installing\u2026"),
]  # fmt: skip


def test_the_progress_setup_ui_shows_each_step(fakes):
    run_steps(ui.ProgressSetupUI())
    assert fakes.progress[0] == ("create", ("VAGVAL Wizard", ""))
    assert updates(fakes.progress) == STEP_TEXTS and fakes.progress[-1] == ("close", ())


def test_the_background_setup_ui_shows_each_step(fakes):
    run_steps(ui.BackgroundSetupUI())
    assert fakes.progress_bg[0][0] == "create"
    assert [(percent, message) for percent, heading, message in updates(fakes.progress_bg)] == STEP_TEXTS
    assert {heading for percent, heading, message in updates(fakes.progress_bg)} == {"VAGVAL Wizard"}
    assert fakes.progress_bg[-1] == ("close", ()) and fakes.progress == []


def test_a_setup_ui_opens_no_dialog_before_the_first_step(fakes):
    ui.ProgressSetupUI().close()
    ui.BackgroundSetupUI().close()
    assert fakes.progress == [] and fakes.progress_bg == []


def test_a_setup_step_never_raises(fakes, monkeypatch):
    def broken_update(self, percent, message=""):
        raise ValueError("a dialog that answers oddly")

    monkeypatch.setattr(xbmcgui.DialogProgress, "update", broken_update)
    setup_ui = ui.ProgressSetupUI()
    setup_ui.step("settings", "subtitles", 0, 2)
    monkeypatch.setattr(ui, "step_text", lambda *args: {}["name"])  # a translation with a field the code lacks
    setup_ui.step("install", "Umbrella", 1, 2)
    setup_ui.close()
    warnings = [line for level, line in fakes.log_records if level == 2]  # xbmc.LOGWARNING
    assert any("ValueError" in line for line in warnings) and any("KeyError" in line for line in warnings)


def test_a_dialog_kodi_closed_during_a_skin_reload_is_no_error(fakes, monkeypatch):
    calls = []

    def update(self, percent, message=""):
        calls.append(percent)
        if len(calls) == 2:
            raise RuntimeError("the dialog is gone")
        STATE.progress.append(("update", (percent, message)))

    monkeypatch.setattr(xbmcgui.DialogProgress, "update", update)
    setup_ui = ui.ProgressSetupUI()
    for n in range(3):
        setup_ui.step("settings", "subtitles", n, 3)
    setup_ui.close()
    assert [event for event, args in fakes.progress].count("create") == 2  # the next step opened a new one
    assert updates(fakes.progress) == [(0, "Applying Kodi settings\u2026"), (66, "Applying Kodi settings\u2026")]


# ---- labels ----------------------------------------------------------------------------------------


def test_category_labels(fakes):
    assert [ui.category_label(c) for c in ("live", "series", "movies", "sports", "kids", "subtitles", "tools")] == [
        "Live TV", "Series", "Movies", "Sports", "Kids", "Subtitles", "Tools",
    ]  # fmt: skip
    assert ui.category_label("documentaries") == "Documentaries"


# ---- a setup that still waits ------------------------------------------------------------------------


def waiting_setup(name="Confluence GR"):
    """A preset's setup waits: its marker, as a smart reset leaves it before the next start."""
    preset = preset_from_dict(preset_dict())
    write_preset_marker(LocalFS(), paths(), PresetMarker(
        "confluence-gr", name, "1.0.0", "smart", ["subtitles"], preset_to_dict(select_parts(preset, ["subtitles"])),
        applied_at="2026-12-19 10:00:00",
    ))  # fmt: skip
    with open(paths().preset_marker, "rb") as fh:
        return fh.read()


@pytest.mark.parametrize("name, shown", [("Confluence GR", "Confluence GR"), ("", "confluence-gr")])
def test_a_preset_is_refused_before_the_checklist_while_a_setup_waits(fakes, name, shown):  # M6
    before = waiting_setup(name)
    install_preset()
    assert messages() == [FINISH_FIRST.format(name=shown)] and checklists() == []
    with open(paths().preset_marker, "rb") as fh:
        assert fh.read() == before  # the waiting setup is left as it was
    assert LOCK not in fakes.window_props


def test_a_damaged_marker_does_not_stop_a_preset(fakes):  # M6
    with open(paths().preset_marker, "wb") as fh:
        fh.write(b"{not json")
    fakes.multiselect_answer = None  # the checklist comes up; cancelled
    install_preset()
    assert len(checklists()) == 1 and messages() == []


def test_a_retry_is_refused_while_a_setup_waits(fakes, monkeypatch):  # M6
    write_rec(failed_parts=["subtitles"])
    before = waiting_setup()
    monkeypatch.setattr(router, "start_preset", lambda *args: pytest.fail("a retry over a waiting setup"))
    route([BASE, "-1", "?action=retry&id=confluence-gr"])
    assert messages() == [FINISH_FIRST.format(name="Confluence GR")]
    with open(paths().preset_marker, "rb") as fh:
        assert fh.read() == before
