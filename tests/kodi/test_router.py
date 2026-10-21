"""The wizard's screens, router and startup service (vagval/kodi/router.py and ui.py) against the fake Kodi.

Labels and dialog texts are checked as the user reads them: the fake xbmcaddon reads the addon's strings.po, so
these tests also pin the string ids. The network is STATE.opener (a FakeOpener), and force_close only records.
"""

import datetime
import hashlib
import json
import os
import runpy
import sys
import xml.etree.ElementTree as ET
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest

from fakestate import ADDON_DIR, SETTINGS_XML, STATE, STRINGS_PO
from helpers import good_build_members, make_profile, read, write_zip
from vagval import CATALOG_URL, KEEPMAP_URL, VERSION
from vagval.core.apply import ApplyReport, KeepOptions
from vagval.core.firstrun import GAVE_UP_FILE, FirstRunResult, UnfinishedApply
from vagval.core.fs import LocalFS
from vagval.core.installer import NOW_FORMAT, InstallOutcome
from vagval.core.package import PackageError
from vagval.core.record import (
    InstallRecord,
    Pending,
    WizardPaths,
    read_json,
    read_record,
    write_json,
    write_pending,
    write_record,
)
from vagval.core.versions import kodi_range_for_major
from vagval.kodi import env, router, ui
from vagval.kodi.router import route, service_main
from vagval.kodi.ui import load_keepmap

MB = 1024 * 1024
BASE = "plugin://plugin.program.vagval/"
ADDON_XML = os.path.join(ADDON_DIR, "addon.xml")
UNREACHABLE = "Can't reach the build list \u2014 check your connection"
GENERIC = "Something went wrong. The details are in the Kodi log."
CLOSES = "[CR]Kodi will close by itself when the install finishes."  # what every install or restore question adds
REOPEN = " Open Kodi again to finish."
FRESH_QUESTION = "This replaces your current addons and settings. A backup is made first. Continue?" + CLOSES
RESTORE_QUESTION = "Restore this backup? Your current setup is replaced." + CLOSES
UNFINISHED = "The last install didn't finish. Restart Kodi \u2014 it will offer to restore your backup."
KEEP_LOGINS_HINT = "Turn off Save data \u2192 Keep logins to install without saving them."


@pytest.fixture(autouse=True)
def wizard(monkeypatch):
    """The router's seams: the opener is the fake network, and closing Kodi is only recorded."""
    monkeypatch.setattr(env, "make_kodi_opener", lambda *args, **kwargs: STATE.opener)
    monkeypatch.setattr(env, "force_close", lambda: setattr(STATE, "force_closed", True))


# ---- helpers ---------------------------------------------------------------------------------------


def argv(action="", handle="1", **params):
    """sys.argv as Kodi passes it; an action that is not a screen runs with handle -1 like a clicked item."""
    query = [("action", action)] + sorted(params.items())
    return [BASE, handle, "?" + urlencode(query)]


def run(action, **params):
    route(argv(action, handle="-1", **params))


def entry(id=None, name="Main", version="2.0.0", kodi="21", size=150 * MB, **over):
    low, high = kodi_range_for_major(int(kodi))
    build_id = id or "main-k%s" % kodi
    doc = {
        "id": build_id, "builder": "vagvalas", "name": name, "version": version, "kodi": {"min": low, "max": high},
        "url": "https://github.com/vagvalas/repo.vagval/releases/download/build-%s-%s/%s-%s.zip" % (
            build_id, version, build_id, version),
        "size": size, "sha256": "0" * 64, "skin": "skin.estuary",
    }  # fmt: skip
    doc.update(over)
    return doc


def serve_catalog(*entries):
    STATE.opener.serve(CATALOG_URL, json.dumps({"schema": 1, "builds": list(entries)}).encode("utf-8"))


def serve_error():
    STATE.opener.fail(CATALOG_URL)
    STATE.opener.fail(KEEPMAP_URL)


def serve_bytes(data):
    STATE.opener.serve(CATALOG_URL, data)


def serve_build():
    """A real build zip (id main 2.0.0 for Kodi 21) at its release URL, and the catalog entry for it."""
    data = read(write_zip(os.path.join(STATE.root, "served.zip"), good_build_members()))
    build = entry(id="main", size=len(data), sha256=hashlib.sha256(data).hexdigest())
    serve_catalog(build)
    STATE.opener.serve(build["url"], data)
    return build


def wizard_paths():
    return WizardPaths.from_home(STATE.home)


def write_rec(build_id="main", name="Main", version="2.0.0", complete=True, failed_binaries=()):
    rec = InstallRecord(
        build_id=build_id, name=name, version=version, kodi_min="21.0.0", kodi_max="21.89.99",
        addons=["plugin.video.seren"], installed_at="2026-10-20 10:00:00", complete=complete,
        failed_binaries=list(failed_binaries),
    )  # fmt: skip
    write_record(LocalFS(), wizard_paths(), rec)
    return rec


def put(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def dialogs(kind=None):
    return [d for d in STATE.dialogs if kind is None or d["kind"] == kind]


def messages(kind="ok"):
    return [d["message"] for d in dialogs(kind)]


def params_of(url):
    return dict(parse_qsl(urlsplit(url).query))


def item(label):
    return next(entry for entry in STATE.listing if entry["label"] == label)


def ended():
    """The endOfDirectory calls as (handle, succeeded)."""
    out = []
    for name, args, kwargs in STATE.plugin_calls:
        if name == "endOfDirectory":
            named = dict(zip(("handle", "succeeded"), args))
            named.update(kwargs)
            out.append((named["handle"], named.get("succeeded", True)))
    return out


def errors_logged():
    return [message for level, message in STATE.log_records if level == 3]  # xbmc.LOGERROR


# ---- the brief's tests -----------------------------------------------------------------------------


def test_builds_shows_only_matching_kodi(fakes):
    fakes.kodi_version("21.3.0")
    serve_catalog(entry(id="a", kodi="20"), entry(id="b", kodi="21", name="Main"))
    route(["plugin://plugin.program.vagval/", "1", "?action=builds"])
    assert [label.startswith("Main") for label in fakes.items] == [True]


def test_no_builds_message(fakes):
    fakes.kodi_version("22.0.0")
    serve_catalog(entry(kodi="20"), entry(kodi="21"))
    route(argv("builds"))
    assert fakes.items == ["No builds for Kodi 22. Builds exist for Kodi 20, 21"]


def test_catalog_unreachable(fakes):
    serve_error()
    route(argv("builds"))
    assert fakes.items == [UNREACHABLE]


def test_catalog_garbage(fakes):
    serve_bytes(b"<html>")
    route(argv("builds"))
    assert fakes.items == [UNREACHABLE]


def test_home_shows_finish_setup_when_incomplete(fakes):
    write_rec(complete=False)
    route(argv(""))
    assert fakes.items[0] == "Finish build setup"


def test_home_shows_update(fakes):
    write_rec(build_id="main", version="2.0.0", complete=True)
    serve_catalog(entry(id="main", version="2.1.0", kodi="21"))
    route(argv(""))
    assert "Update available: v2.1.0" in fakes.items


def test_install_declined_does_nothing(fakes):
    serve_catalog(entry(id="main"))
    fakes.yesno_answers([False])
    run("install", id="main", version="2.0.0", mode="fresh")
    assert fakes.force_closed is False and fakes.downloads == []
    assert messages("yesno") == [FRESH_QUESTION] and fakes.progress == []


def test_bundled_keepmap_used_when_offline(fakes):
    serve_error()
    assert "plugin.video.seren" in load_keepmap(fakes.opener)


def test_addon_xml_requirements():
    x = ET.parse(ADDON_XML).getroot()
    assert x.get("version") == "2.0.0" and {(i.get("addon"), i.get("version")) for i in x.iter("import")} == {
        ("xbmc.python", "3.0.1"),
        ("script.module.certifi", "2023.5.7"),
    }


def test_addon_xml_entry_points_and_version():
    root = ET.parse(ADDON_XML).getroot()
    points = {e.get("point"): e for e in root.iter("extension")}
    assert points["xbmc.python.pluginsource"].get("library") == "default.py"
    assert points["xbmc.python.pluginsource"].findtext("provides") == "executable"
    assert points["xbmc.service"].get("library") == "service.py"  # starts at login, Kodi's default
    assert root.get("id") == "plugin.program.vagval" and root.get("name") == "VAGVAL Wizard"
    assert root.get("version") == VERSION


# ---- routing ---------------------------------------------------------------------------------------


def test_home_menu_without_a_build(fakes):
    route([BASE, "1", ""])
    assert fakes.items == ["No build installed", "Builds", "Save data", "Backup / Restore", "Maintenance", "About"]
    assert fakes.opener.requests == []  # nothing to compare with: no catalog fetch
    assert ended() == [(1, True)]


def test_home_menu_links(fakes):
    route(argv("home"))
    links = {entry["label"]: (params_of(entry["url"]), entry["folder"]) for entry in fakes.listing}
    assert links["Builds"] == ({"action": "builds"}, True)
    assert links["Save data"] == ({"action": "savedata"}, False)
    assert links["Backup / Restore"] == ({"action": "backups"}, True)
    assert links["Maintenance"] == ({"action": "maintenance"}, True)
    assert links["About"] == ({"action": "about"}, True)
    assert all(entry["url"].startswith(BASE + "?") for entry in fakes.listing)


def test_unknown_action_does_nothing(fakes):
    route(argv("format_the_disk"))
    assert ended() == [(1, False)] and fakes.dialogs == []  # Kodi is not left waiting for a listing


def test_an_action_never_lists_anything(fakes, monkeypatch):
    seen = capture_install(monkeypatch)
    serve_catalog(entry(id="main"))
    route(argv("install", handle="-1", id="main", version="2.0.0", mode="fresh"))
    assert seen and fakes.plugin_calls == []


def test_inert_items_do_nothing_when_clicked(fakes):
    route(argv(""))
    noop = item("No build installed")["url"]
    STATE.plugin_calls.clear()
    route([BASE, "-1", "?" + urlsplit(noop).query])
    assert fakes.plugin_calls == [] and fakes.dialogs == []


def test_a_failing_screen_shows_a_generic_error_and_ends_the_listing(fakes, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(router, "setup_unfinished", broken)
    route(argv(""))
    assert messages() == [GENERIC]
    assert ended() == [(1, False)]
    assert any("Traceback" in line and "boom" in line for line in errors_logged())


def test_default_py_routes_sys_argv(monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))  # default.py puts resources/lib first
    seen = []
    monkeypatch.setattr(router, "route", seen.append)
    monkeypatch.setattr(sys, "argv", [BASE, "7", "?action=about"])
    runpy.run_path(os.path.join(ADDON_DIR, "default.py"), run_name="__main__")
    assert seen == [[BASE, "7", "?action=about"]]


def test_service_py_runs_the_service(monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))
    seen = []
    monkeypatch.setattr(router, "service_main", lambda: seen.append("ran"))
    runpy.run_path(os.path.join(ADDON_DIR, "service.py"), run_name="__main__")
    assert seen == ["ran"]


# ---- home ------------------------------------------------------------------------------------------


def test_home_current_build_without_update(fakes):
    write_rec(version="2.1.0")
    serve_catalog(entry(id="main", version="2.1.0"))
    route(argv(""))
    assert fakes.items == [
        "Current build: Main v2.1.0", "Builds", "Save data", "Backup / Restore", "Maintenance", "About",
    ]  # fmt: skip


def test_home_update_opens_the_build_details(fakes):
    write_rec()
    serve_catalog(entry(id="main", version="2.1.0"), entry(id="main", version="2.0.5"))
    route(argv(""))
    update = item("Update available: v2.1.0")
    assert params_of(update["url"]) == {"action": "build", "id": "main", "version": "2.1.0"} and update["folder"]
    assert fakes.items.index("Update available: v2.1.0") == fakes.items.index("Current build: Main v2.0.0") + 1


def test_home_update_only_within_this_kodi(fakes):
    fakes.kodi_version("21.2.0")
    write_rec()
    serve_catalog(entry(id="main", version="3.0.0", kodi="22"))
    route(argv(""))
    assert not [label for label in fakes.items if label.startswith("Update available")]


def test_home_without_the_catalog_still_shows_the_menu(fakes):
    write_rec()
    serve_error()
    route(argv(""))
    assert fakes.items == [
        "Current build: Main v2.0.0", "Builds", "Save data", "Backup / Restore", "Maintenance", "About",
    ]  # fmt: skip
    assert fakes.dialogs == []


def test_home_finish_setup_links_to_maintenance(fakes):
    put(wizard_paths().pending, b"{}")
    route(argv(""))
    assert fakes.items[0] == "Finish build setup"
    assert params_of(item("Finish build setup")["url"]) == {"action": "maint", "op": "finish_setup"}


@pytest.mark.parametrize("state", ["gave_up", "failed_binaries"])
def test_home_finish_setup_for_a_given_up_or_partial_setup(fakes, state):
    if state == "gave_up":
        write_rec()
        put(os.path.join(wizard_paths().data, GAVE_UP_FILE), b"{}")
    else:
        write_rec(failed_binaries=["inputstream.adaptive"])
    route(argv(""))
    assert fakes.items[0] == "Finish build setup"


def test_home_has_no_finish_setup_when_complete(fakes):
    write_rec()
    route(argv(""))
    assert "Finish build setup" not in fakes.items


# ---- builds ----------------------------------------------------------------------------------------


def test_build_rows(fakes):
    serve_catalog(
        entry(id="main", name="Main", size=150 * MB, description="The main build", preview="https://x.test/p.jpg"),
    )
    route(argv("builds"))
    row = item("Main  v2.0.0  (150 MB)")
    assert params_of(row["url"]) == {"action": "build", "id": "main", "version": "2.0.0"} and row["folder"]
    assert row["plot"] == "The main build" and row["art"]["thumb"] == "https://x.test/p.jpg"
    assert ended() == [(1, True)]


def test_builds_show_the_newest_version_of_each_build(fakes):
    serve_catalog(
        entry(id="main", version="2.0.0"), entry(id="main", version="2.1.0"),
        entry(id="lite", name="Lite", version="1.0.0", size=40 * MB),
    )  # fmt: skip
    route(argv("builds"))
    assert fakes.items == ["Lite  v1.0.0  (40 MB)", "Main  v2.1.0  (150 MB)"]


def test_kodi_22_release_candidate_reads_as_22(fakes):
    fakes.kodi_version("21.90.901")
    serve_catalog(entry(kodi="21"))
    route(argv("builds"))
    assert fakes.items == ["No builds for Kodi 22. Builds exist for Kodi 21"]


def test_an_empty_catalog(fakes):
    serve_catalog()
    route(argv("builds"))
    assert fakes.items == ["There are no builds in the build list yet."]


def test_catalog_http_error(fakes):
    STATE.opener.serve(CATALOG_URL, b"not found", status=404)
    route(argv("builds"))
    assert fakes.items == [UNREACHABLE]


def test_bad_entries_are_skipped_and_logged(fakes):
    serve_catalog(entry(id="main"), {"id": "broken"})
    route(argv("builds"))
    assert fakes.items == ["Main  v2.0.0  (150 MB)"]
    assert any("broken" in line for level, line in fakes.log_records if level == 2)  # LOGWARNING


def test_catalog_url_comes_from_the_settings(fakes):
    fakes.settings["catalog_url"] = "https://example.test/mine.json"
    STATE.opener.serve("https://example.test/mine.json", json.dumps({"schema": 1, "builds": [entry()]}).encode())
    route(argv("builds"))
    assert fakes.opener.requests == ["https://example.test/mine.json"] and len(fakes.items) == 1


def test_load_catalog_never_raises(fakes, monkeypatch):
    def exploding(url, headers):
        raise RuntimeError("unexpected")

    entries, error = ui.load_catalog(exploding)
    assert entries == [] and error == UNREACHABLE


def test_load_catalog_returns_the_entries(fakes):
    serve_catalog(entry(id="main"))
    entries, error = ui.load_catalog(fakes.opener)
    assert error == "" and [e.id for e in entries] == ["main"]


# ---- build details ---------------------------------------------------------------------------------


def test_build_details(fakes):
    serve_catalog(entry(id="main", size=150 * MB, preview="https://x.test/p.jpg", description="Fast and clean"))
    route(argv("build", id="main", version="2.0.0"))
    assert fakes.items == [
        "Version 2.0.0 \u00b7 150 MB \u00b7 skin skin.estuary", "What's new", "Fresh install", "Update (keep my stuff)",
    ]  # fmt: skip
    first = fakes.listing[0]
    assert first["art"]["thumb"] == "https://x.test/p.jpg" and first["plot"] == "Fast and clean"
    assert params_of(item("What's new")["url"]) == {"action": "changelog", "id": "main", "version": "2.0.0"}
    assert params_of(item("Fresh install")["url"]) == {
        "action": "install", "id": "main", "version": "2.0.0", "mode": "fresh",
    }  # fmt: skip
    assert params_of(item("Update (keep my stuff)")["url"])["mode"] == "update"
    assert not item("Fresh install")["folder"]


def test_build_details_of_a_build_no_longer_listed(fakes):
    serve_catalog(entry(id="main"))
    route(argv("build", id="main", version="1.0.0"))
    assert fakes.items == ["This build is no longer in the build list."]


def test_build_details_offline(fakes):
    serve_error()
    route(argv("build", id="main", version="2.0.0"))
    assert fakes.items == [UNREACHABLE]


def test_whats_new_opens_the_changelog(fakes):
    serve_catalog(entry(id="main", changelog="New skin\nFaster start"))
    run("changelog", id="main", version="2.0.0")
    assert dialogs("textviewer") == [
        {"kind": "textviewer", "heading": "Main v2.0.0", "message": "New skin\nFaster start"}
    ]


def test_whats_new_without_notes(fakes):
    serve_catalog(entry(id="main"))
    run("changelog", id="main", version="2.0.0")
    assert messages("textviewer") == ["No notes for this version."]


# ---- install ---------------------------------------------------------------------------------------


def test_update_asks_with_the_build_name(fakes):
    serve_catalog(entry(id="main", name="Main"))
    fakes.yesno_answers([False])
    run("install", id="main", version="2.0.0", mode="update")
    assert messages("yesno") == ["Update Main to v2.0.0? Your logins, favourites and sources are kept." + CLOSES]


@pytest.mark.parametrize("settings, sentence", [
    ({}, "Your logins, favourites and sources are kept."),
    ({"keep_sources": "false"}, "Your logins and favourites are kept."),
    ({"keep_logins": "false", "keep_favourites": "false"}, "Your sources are kept."),
    ({"keep_advancedsettings": "true"}, "Your logins, favourites, sources and advanced settings are kept."),
    ({"keep_logins": "false", "keep_favourites": "false", "keep_sources": "false", "keep_advancedsettings": "true"},
     "Your advanced settings are kept."),
    ({"keep_logins": "false", "keep_favourites": "false", "keep_sources": "false"},
     "Nothing from your current setup is kept."),
])  # fmt: skip
def test_the_update_question_says_only_what_save_data_keeps(fakes, monkeypatch, settings, sentence):
    serve_catalog(entry(id="main", name="Main"))
    seen = capture_install(monkeypatch)
    fakes.settings.update(settings)
    run("install", id="main", version="2.0.0", mode="update")
    assert messages("yesno") == ["Update Main to v2.0.0? " + sentence + CLOSES]
    assert seen["keep"] == ui.keep_options()  # the install keeps what the question said


def test_install_offline_says_so_and_asks_nothing(fakes):
    serve_error()
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages() == [UNREACHABLE] and messages("yesno") == []


def test_install_of_a_build_no_longer_listed(fakes):
    serve_catalog(entry(id="main"))
    run("install", id="main", version="9.9.9", mode="fresh")
    assert messages() == ["This build is no longer in the build list."] and messages("yesno") == []


def test_install_with_an_unknown_mode_does_nothing(fakes):
    serve_catalog(entry(id="main"))
    run("install", id="main", version="2.0.0", mode="wipe")
    assert fakes.dialogs == [] and fakes.opener.requests == []


def test_fresh_install_end_to_end(fakes):
    make_profile(fakes.home)
    build = serve_build()
    run("install", id="main", version="2.0.0", mode="fresh")
    assert fakes.downloads == [build["url"]]
    assert messages("yesno") == [FRESH_QUESTION]
    assert messages() == [] and fakes.force_closed is True  # told before the install: no dialog after it
    paths = wizard_paths()
    assert read_json(LocalFS(), paths.pending)["build_id"] == "main"
    assert read_record(LocalFS(), paths).version == "2.0.0"
    assert [event for event, args in fakes.progress if event in ("create", "close")] == ["create", "close"]
    assert fakes.progress[0][1][0] == "VAGVAL Wizard"
    assert all(0 <= args[0] <= 100 for event, args in fakes.progress if event == "update")
    assert "Downloading\u2026" in [args[1] for event, args in fakes.progress if event == "update"]
    assert fakes.waits == []  # no download retry, and no real sleep either (time.sleep fails the test)


@pytest.mark.parametrize("platform", ["TVOS", "IOS"])
def test_install_on_tvos_tells_the_user_to_reopen_kodi_and_waits_before_closing(fakes, fake_conditions,
                                                                                monkeypatch, platform):  # fmt: skip
    fake_conditions({"System.Platform." + platform, "System.Platform.OSX"})
    serve_catalog(entry(id="main"))
    monkeypatch.setattr(router, "install_build", lambda env_, entry_, mode, keep: InstallOutcome(True))
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages("yesno") == [FRESH_QUESTION + REOPEN] and messages() == []
    assert fakes.waits == [1] and fakes.force_closed  # a second for the NSUserDefaults-backed settings to land


def test_install_elsewhere_closes_kodi_without_waiting(fakes, fake_conditions, monkeypatch):
    fake_conditions({"System.Platform.Windows"})
    serve_catalog(entry(id="main"))
    monkeypatch.setattr(router, "install_build", lambda env_, entry_, mode, keep: InstallOutcome(True))
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages("yesno") == [FRESH_QUESTION] and fakes.waits == [] and fakes.force_closed


def capture_install(monkeypatch, outcome=None):
    seen = {}

    def fake_install(install_env, build, mode, keep):
        seen.update(env=install_env, entry=build, mode=mode, keep=keep)
        return outcome or InstallOutcome(True)

    monkeypatch.setattr(router, "install_build", fake_install)
    return seen


def test_keep_options_come_from_the_settings(fakes, monkeypatch):
    serve_catalog(entry(id="main"))
    seen = capture_install(monkeypatch)
    fakes.settings.update(keep_logins="false", keep_sources="false", keep_advancedsettings="true")
    run("install", id="main", version="2.0.0", mode="update")
    assert seen["keep"] == KeepOptions(logins=False, favourites=True, sources=False, advancedsettings=True)
    assert seen["mode"] == "update" and seen["entry"].id == "main"


def test_keep_options_default_to_the_settings_xml_defaults(fakes, monkeypatch):
    serve_catalog(entry(id="main"))
    seen = capture_install(monkeypatch)
    run("install", id="main", version="2.0.0", mode="fresh")
    assert seen["keep"] == KeepOptions(logins=True, favourites=True, sources=True, advancedsettings=False)


def test_the_install_env(fakes, monkeypatch):
    serve_catalog(entry(id="main"))
    seen = capture_install(monkeypatch)
    disk = []
    monkeypatch.setattr(env, "free_bytes", lambda path: disk.append(path) or 12345)
    fakes.kodi_version("21.1.0")
    run("install", id="main", version="2.0.0", mode="fresh")
    install_env = seen["env"]
    assert install_env.paths == wizard_paths() and install_env.kodi_version == "21.1.0"
    assert install_env.free_bytes() == 12345 and disk == [env.home_path()]
    assert install_env.opener is fakes.opener and "plugin.video.seren" in install_env.km
    datetime.datetime.strptime(install_env.now(), NOW_FORMAT)
    install_env.sleep(2.0)
    assert fakes.waits == [2.0]


def test_the_progress_ui(fakes, monkeypatch):
    serve_catalog(entry(id="main"))
    seen = capture_install(monkeypatch)
    run("install", id="main", version="2.0.0", mode="fresh")
    progress_ui = seen["env"].ui
    progress_ui.progress("download", 40)
    progress_ui.progress("download", 40)  # the same again: no new update
    progress_ui.progress("install", 100)
    updates = [args for event, args in fakes.progress if event == "update"]
    assert updates[-2:] == [(40, "Downloading\u2026"), (100, "Installing\u2026")]
    assert progress_ui.cancelled() is False
    fakes.progress_cancelled = True
    assert progress_ui.cancelled() is True
    fakes.progress_cancelled = False
    fakes.abort_requested = True
    assert progress_ui.cancelled() is True
    fakes.yesno_answers([False])
    assert progress_ui.confirm_without_backup(900, 600) is False
    assert messages("yesno")[-1] == (
        "There's room for the install but not for the automatic backup (900 MB needed, 600 MB free). "
        "Install without a backup?"
    )


REASONS = [
    ("unfinished_install", UNFINISHED),
    ("kodi_version", "This build isn't made for your Kodi version."),
    ("no_space", "There isn't enough free space for this build."),
    ("cancelled", "Install cancelled. Nothing was changed."),
    ("download:cancelled", "Install cancelled. Nothing was changed."),
    ("download:network", "The download failed \u2014 check your connection."),
    ("download:checksum_mismatch", "The download was damaged, so it wasn't used. Try again."),
    ("download:size_mismatch", "The download was damaged, so it wasn't used. Try again."),
    ("download:http_404", "The server refused the download (HTTP 404)."),
    ("download:insecure_url", "The build's download address isn't secure, so it wasn't used."),
    ("download:write_failed", "The download couldn't be saved \u2014 check the free space."),
    ("download:something_new", "The download failed (something_new)."),
    ("invalid_build", "The build failed its safety check, so nothing was installed."),
    ("backup_failed", "The automatic backup couldn't be made, so nothing was installed."),
    ("logins_unreadable", "A login store couldn't be read. " + KEEP_LOGINS_HINT),
    ("save_failed", "The wizard couldn't save its own data, so nothing was changed."),
    ("invalid_backup", "This backup can't be restored on this Kodi."),
    ("brand_new_reason", "The install failed (brand_new_reason)."),
]


@pytest.mark.parametrize("reason, sentence", REASONS)
def test_every_failure_reason_has_a_sentence_and_shows_the_detail(fakes, monkeypatch, reason, sentence):
    serve_catalog(entry(id="main"))
    capture_install(monkeypatch, InstallOutcome(False, reason, "first cause\nsecond cause"))
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages() == [sentence + "[CR]first cause[CR]second cause"]
    assert fakes.force_closed is False


def test_a_failure_without_detail_is_the_sentence_alone(fakes, monkeypatch):
    serve_catalog(entry(id="main"))
    capture_install(monkeypatch, InstallOutcome(False, "cancelled"))
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages() == ["Install cancelled. Nothing was changed."]


@pytest.mark.parametrize("detail, addon", [
    ("plugin.video.fenlight: cannot read the settings database: database is locked", "plugin.video.fenlight"),
    ("[Errno 13] Permission denied: '/k/userdata/addon_data/plugin.video.seren/settings.xml'", "plugin.video.seren"),
    ("C:\\Kodi\\userdata\\addon_data\\plugin.video.umbrella\\settings.xml: I/O error", "plugin.video.umbrella"),
])  # fmt: skip
def test_unreadable_logins_name_the_addon(fakes, monkeypatch, detail, addon):
    serve_catalog(entry(id="main"))
    capture_install(monkeypatch, InstallOutcome(False, "logins_unreadable", detail, backup="/b/auto.zip"))
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages() == ["The logins of %s couldn't be read. %s[CR]%s" % (addon, KEEP_LOGINS_HINT, detail)]


def test_a_download_failure_shows_the_cause(fakes, monkeypatch):
    serve_catalog(entry(id="main"))
    capture_install(monkeypatch, InstallOutcome(False, "download:network", "URLError: <urlopen error timed out>"))
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages() == [
        "The download failed \u2014 check your connection.[CR]URLError: <urlopen error timed out>"
    ]


def test_a_real_download_failure(fakes):
    build = serve_build()
    STATE.opener.serve(build["url"], b"gone", status=404)
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages() == ["The server refused the download (HTTP 404)."] and not fakes.force_closed


def test_a_long_detail_is_cut_to_ten_lines(fakes, monkeypatch):
    serve_catalog(entry(id="main"))
    detail = "\n".join("problem %d" % n for n in range(1, 16))
    capture_install(monkeypatch, InstallOutcome(False, "invalid_build", detail))
    run("install", id="main", version="2.0.0", mode="fresh")
    shown = messages()[0].split("[CR]")
    assert shown[1:] == ["problem %d" % n for n in range(1, 11)] + ["\u2026and 5 more"]


def warnings_logged():
    return [message for level, message in STATE.log_records if level == 2]  # xbmc.LOGWARNING


def test_success_logs_the_locked_files_and_warnings_and_shows_nothing(fakes, monkeypatch):
    serve_catalog(entry(id="main"))
    report = ApplyReport(locked=["C:/k/addons/x/x.dll", "C:/k/userdata/Database/Addons33.db-wal"],
                         removed_addons=[], pending_logins={}, db_written=True,
                         emptied=["C:/k/userdata/Database/MyVideos131.db"])  # fmt: skip
    detail = "cannot remove the saved logins k\nLogins not saved for: plugin.video.fen: no such column: x"
    capture_install(monkeypatch, InstallOutcome(True, detail=detail, report=report))
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages() == [] and fakes.force_closed
    logged = "\n".join(warnings_logged())
    for line in ("cannot remove the saved logins k", "Logins not saved for: plugin.video.fen: no such column: x",
                 "C:/k/addons/x/x.dll", "C:/k/userdata/Database/Addons33.db-wal"):  # fmt: skip
        assert line in logged
    assert "MyVideos131.db" not in logged  # an emptied database is expected: logged, but not as a warning
    assert any("C:/k/userdata/Database/MyVideos131.db" in line for level, line in fakes.log_records if level == 1)


def test_success_without_warnings_only_closes(fakes, monkeypatch):
    serve_catalog(entry(id="main"))
    report = ApplyReport(locked=[], removed_addons=[], pending_logins={}, db_written=True)
    capture_install(monkeypatch, InstallOutcome(True, report=report))
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages() == [] and fakes.force_closed and warnings_logged() == []


@pytest.mark.parametrize("outcome, sentence", [
    (InstallOutcome(False, "apply_failed_restored", "OSError: locked", backup="/b/auto.zip"),
     "The install failed, so your previous setup was put back. Kodi will now close to finish restoring it."),
    (InstallOutcome(False, "apply_failed", "OSError: locked", backup="/b/auto.zip"),
     "The install failed and your previous setup couldn't be put back. Kodi will now close; when it starts again it "
     "will offer to restore your backup."),
    (InstallOutcome(False, "apply_failed", "OSError: locked"),
     "The install failed and there was no backup to put back. Kodi will now close; install the build again once it "
     "starts."),
])  # fmt: skip
def test_a_failed_apply_closes_kodi(fakes, monkeypatch, outcome, sentence):
    serve_catalog(entry(id="main"))
    capture_install(monkeypatch, outcome)
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages() == [sentence + "[CR]OSError: locked"] and fakes.force_closed


def test_a_failed_apply_on_ios_adds_the_reopen_hint_before_the_detail(fakes, monkeypatch, fake_conditions):
    fake_conditions({"System.Platform.IOS"})
    serve_catalog(entry(id="main"))
    capture_install(monkeypatch, InstallOutcome(False, "apply_failed_restored", "OSError: locked", backup="/b.zip"))
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages()[0].endswith("restoring it." + REOPEN + "[CR]OSError: locked")


def test_an_unexpected_install_error_is_logged_not_shown(fakes, monkeypatch):
    serve_catalog(entry(id="main"))

    def broken(*args):
        raise RuntimeError("free_bytes exploded")

    monkeypatch.setattr(router, "install_build", broken)
    run("install", id="main", version="2.0.0", mode="fresh")
    assert messages() == [GENERIC] and not fakes.force_closed
    assert any("Traceback" in line and "free_bytes exploded" in line for line in errors_logged())
    assert fakes.progress[-1] == ("close", ())


# ---- save data -------------------------------------------------------------------------------------


def test_save_data_opens_the_settings(fakes):
    run("savedata")
    assert fakes.settings_opened == 1


def test_settings_xml():
    root = ET.parse(SETTINGS_XML).getroot()
    assert root.get("version") == "1"
    settings = {s.get("id"): s for s in root.iter("setting")}
    expected = {
        "keep_logins": "true", "keep_favourites": "true", "keep_sources": "true", "keep_advancedsettings": "false",
    }  # fmt: skip
    for setting_id, default in expected.items():
        assert settings[setting_id].get("type") == "boolean" and settings[setting_id].findtext("default") == default
    catalog = settings["catalog_url"]
    assert catalog.get("type") == "string" and catalog.findtext("default") == CATALOG_URL
    assert catalog.findtext("visible") == "false"
    category = root.find("./section/category")
    assert STATE.localized(int(category.get("label"))) == "Save data"


# ---- backup / restore ------------------------------------------------------------------------------


def test_backups_screen_lists_the_newest_first(fakes):
    backups = wizard_paths().backups
    put(os.path.join(backups, "auto-20261020-100000.zip"), b"a" * (2 * MB))
    put(os.path.join(backups, "manual-20261021-093000.zip"), b"m" * MB)
    put(os.path.join(backups, "auto-20261020-100000.zip.record.json"), b"{}")
    put(os.path.join(backups, "notes.txt"), b"x")
    route(argv("backups"))
    assert fakes.items == [
        "Make a backup now", "manual \u00b7 2026-10-21 09:30 \u00b7 1 MB", "auto \u00b7 2026-10-20 10:00 \u00b7 2 MB",
    ]  # fmt: skip
    assert params_of(item("Make a backup now")["url"]) == {"action": "backup_now"}
    newest = params_of(fakes.listing[1]["url"])
    assert newest == {"action": "restore", "path": os.path.join(backups, "manual-20261021-093000.zip")}


def test_backups_screen_without_backups(fakes):
    route(argv("backups"))
    assert fakes.items == ["Make a backup now"]


def test_backup_now_makes_a_manual_backup(fakes):
    make_profile(fakes.home)
    run("backup_now")
    names = os.listdir(wizard_paths().backups)
    assert len(names) == 1 and names[0].startswith("manual-") and names[0].endswith(".zip")
    assert messages() == ["Backup saved: " + names[0]]
    assert "Container.Refresh" in fakes.builtins
    assert fakes.progress[-1] == ("close", ())


def test_a_failed_backup_says_why(fakes, monkeypatch):
    def failing(install_env, label):
        assert label == "manual"
        raise PackageError(["not enough space for the backup"])

    monkeypatch.setattr(router, "make_backup", failing)
    run("backup_now")
    assert messages() == ["The backup couldn't be made.[CR]not enough space for the backup"]


def make_backup_zip(name="manual-20261021-093000.zip"):
    path = os.path.join(wizard_paths().backups, name)
    put(path, b"PK backup")
    return path


def test_restore_asks_first(fakes, monkeypatch):
    path = make_backup_zip()
    monkeypatch.setattr(router, "restore_backup", lambda *args: pytest.fail("restored without asking"))
    fakes.yesno_answers([False])
    run("restore", path=path)
    assert messages("yesno") == [RESTORE_QUESTION]
    assert not fakes.force_closed


def test_restore_closes_kodi(fakes, monkeypatch):
    path = make_backup_zip()
    seen = []

    def fake_restore(install_env, backup_zip):
        seen.append((install_env.paths, backup_zip))
        return InstallOutcome(True, backup=backup_zip)

    monkeypatch.setattr(router, "restore_backup", fake_restore)
    run("restore", path=path)
    assert seen == [(wizard_paths(), path)]
    assert messages("yesno") == [RESTORE_QUESTION] and messages() == [] and fakes.force_closed


def test_restore_on_ios_says_to_reopen_kodi_and_waits_before_closing(fakes, fake_conditions, monkeypatch):
    fake_conditions({"System.Platform.IOS"})
    path = make_backup_zip()
    monkeypatch.setattr(router, "restore_backup", lambda install_env, zip_path: InstallOutcome(True, backup=zip_path))
    run("restore", path=path)
    assert messages("yesno") == [RESTORE_QUESTION + REOPEN] and messages() == []
    assert fakes.waits == [1] and fakes.force_closed


@pytest.mark.parametrize("outcome, closes, sentence", [
    (InstallOutcome(False, "invalid_backup", "not a backup"), False, "This backup can't be restored on this Kodi."),
    (InstallOutcome(False, "save_failed", "disk full"), False,
     "The wizard couldn't save its own data, so nothing was changed."),
    (InstallOutcome(False, "apply_failed", "locked", backup="/b.zip"), True,
     "The backup couldn't be restored. Kodi will now close; when it starts again it will offer the backup again."),
])  # fmt: skip
def test_a_failed_restore(fakes, monkeypatch, outcome, closes, sentence):
    path = make_backup_zip()
    monkeypatch.setattr(router, "restore_backup", lambda *args: outcome)
    run("restore", path=path)
    assert messages() == [sentence + "[CR]" + outcome.detail] and fakes.force_closed is closes


@pytest.mark.parametrize("where", ["outside", "missing", "not_a_backup_name"])
def test_restore_only_takes_a_backup_of_the_wizard(fakes, monkeypatch, tmp_path, where):
    if where == "outside":
        path = str(tmp_path / "manual-20261021-093000.zip")
        put(path, b"PK")
    elif where == "missing":
        path = os.path.join(wizard_paths().backups, "manual-20261021-093000.zip")
    else:
        path = os.path.join(wizard_paths().backups, "settings.xml")
        put(path, b"<x/>")
    monkeypatch.setattr(router, "restore_backup", lambda *args: pytest.fail("restored"))
    run("restore", path=path)
    assert messages() == ["That backup isn't there any more."] and messages("yesno") == []


def test_backup_and_restore_end_to_end(fakes):
    make_profile(fakes.home)
    run("backup_now")
    (name,) = os.listdir(wizard_paths().backups)
    run("restore", path=os.path.join(wizard_paths().backups, name))
    assert messages() == ["Backup saved: " + name] and fakes.force_closed  # nothing shown after the restore
    assert read_json(LocalFS(), wizard_paths().pending)["mode"] == "restore"


# ---- maintenance -----------------------------------------------------------------------------------


def test_maintenance_items(fakes):
    route(argv("maintenance"))
    assert fakes.items == [
        "Clear cache", "Clear packages", "Clear thumbnails (closes Kodi)", "View the Kodi log", "Copy the Kodi log",
        "Finish build setup",
    ]  # fmt: skip
    ops = [params_of(entry["url"]) for entry in fakes.listing]
    assert ops == [{"action": "maint", "op": op} for op in (
        "cache", "packages", "thumbnails", "viewlog", "copylog", "finish_setup")]  # fmt: skip


def test_clear_cache_shows_what_was_freed(fakes):
    put(os.path.join(fakes.temp, "a.tmp"), b"x" * (3 * MB))
    put(os.path.join(fakes.temp, "kodi.log"), b"log stays")
    run("maint", op="cache")
    assert messages() == ["Freed 3.0 MB."]
    assert os.listdir(fakes.temp) == ["kodi.log"]


def test_clear_packages(fakes):
    put(os.path.join(fakes.home, "addons", "packages", "a.zip"), b"x" * (MB // 2))
    run("maint", op="packages")
    assert messages() == ["Freed 0.5 MB."] and os.listdir(os.path.join(fakes.home, "addons", "packages")) == []


def test_clear_thumbnails_closes_kodi(fakes):
    put(os.path.join(fakes.home, "userdata", "Thumbnails", "0", "a.jpg"), b"x" * MB)
    run("maint", op="thumbnails")
    assert messages() == ["Freed 1.0 MB.[CR]Kodi will now close so thumbnails can rebuild."] and fakes.force_closed


def test_view_log_shows_the_last_300_lines(fakes):
    put(os.path.join(fakes.logpath, "kodi.log"), "\n".join("line %d" % n for n in range(1, 501)).encode())
    run("maint", op="viewlog")
    (viewer,) = dialogs("textviewer")
    assert viewer["heading"] == "Kodi log"
    assert viewer["message"].splitlines() == ["line %d" % n for n in range(201, 501)]


def test_view_log_without_a_log(fakes):
    run("maint", op="viewlog")
    assert messages() == ["The Kodi log isn't there."] and dialogs("textviewer") == []


def test_copy_log(fakes, tmp_path, monkeypatch):
    put(os.path.join(fakes.logpath, "kodi.log"), b"now")
    put(os.path.join(fakes.logpath, "kodi.old.log"), b"before")
    monkeypatch.setattr(router, "_stamp", lambda: "20261021-0930")
    fakes.browse_answer = str(tmp_path) + os.sep
    run("maint", op="copylog")
    (browse,) = dialogs("browse")
    assert browse["type"] == 3 and browse["heading"] == "Copy log to\u2026" and browse["shares"] == "files"
    assert sorted(os.listdir(str(tmp_path))) == ["kodi-20261021-0930.log", "kodi-old-20261021-0930.log"]
    assert read(str(tmp_path / "kodi-old-20261021-0930.log")) == b"before"
    assert messages() == ["Log copied to " + str(tmp_path) + os.sep]
    assert set(fakes.vfs_writes) == {str(tmp_path / "kodi-20261021-0930.log"),
                                     str(tmp_path / "kodi-old-20261021-0930.log")}  # through KodiFS


def test_copy_log_without_an_old_log(fakes, tmp_path):
    put(os.path.join(fakes.logpath, "kodi.log"), b"now")
    fakes.browse_answer = str(tmp_path)
    run("maint", op="copylog")
    (name,) = os.listdir(str(tmp_path))
    assert name.startswith("kodi-") and not name.startswith("kodi-old-") and name.endswith(".log")


def test_copy_log_cancelled(fakes):
    put(os.path.join(fakes.logpath, "kodi.log"), b"now")
    fakes.browse_answer = ""
    run("maint", op="copylog")
    assert messages() == [] and fakes.vfs_writes == []


def test_copy_log_that_fails(fakes, tmp_path):
    put(os.path.join(fakes.logpath, "kodi.log"), b"now")
    fakes.browse_answer = str(tmp_path)
    fakes.write_ok = False
    run("maint", op="copylog")
    assert messages()[0].startswith("The log couldn't be copied.[CR]")


def fake_retry(monkeypatch, effect=None):
    calls = []

    def retry(fs, paths, ops, km):
        calls.append({"paths": paths, "lock": STATE.window_props.get((10000, "vagval.firstrun")), "km": km})
        if effect is not None:
            raise effect
        return FirstRunResult("ready", [])

    monkeypatch.setattr(router, "retry_setup", retry)
    return calls


NOTHING_TO_FINISH = "There's no build to finish setting up."


def test_finish_setup_runs_retry_setup_under_the_lock(fakes, monkeypatch):
    write_rec(complete=False)
    calls = fake_retry(monkeypatch)
    run("maint", op="finish_setup")
    assert len(calls) == 1 and calls[0]["paths"] == wizard_paths() and calls[0]["lock"] == "firstrun"
    assert "plugin.video.seren" in calls[0]["km"]
    assert (10000, "vagval.firstrun") not in fakes.window_props
    assert "Container.Refresh" in fakes.builtins


def test_finish_setup_waits_for_the_service(fakes, monkeypatch):
    calls = fake_retry(monkeypatch)
    fakes.window_props[(10000, "vagval.firstrun")] = "firstrun"
    run("maint", op="finish_setup")
    assert calls == [] and messages() == [SETUP_RUNNING]
    assert fakes.window_props[(10000, "vagval.firstrun")] == "firstrun"  # still the service's


@pytest.mark.parametrize("effect, message", [
    (UnfinishedApply("applying.json names an install that did not finish"), UNFINISHED),
    (ValueError("a bug deep in the setup run"), GENERIC),
    (OSError("cannot read install.json"), GENERIC),
    (RuntimeError("bug"), GENERIC),
])  # fmt: skip
def test_finish_setup_failures(fakes, monkeypatch, effect, message):
    write_rec(complete=False)
    fake_retry(monkeypatch, effect)
    run("maint", op="finish_setup")
    assert messages() == [message]
    assert (10000, "vagval.firstrun") not in fakes.window_props
    if message == GENERIC:
        assert any("Traceback" in line and str(effect) in line for line in errors_logged())


def test_a_value_error_after_setup_work_is_an_error_not_nothing_to_finish(fakes, monkeypatch):
    # retry_setup counts the attempt in pending.json first; a ValueError after that (here a UnicodeDecodeError, as
    # a login store could give) is a failure of the run, not a sign that there was nothing to finish.
    write_rec(complete=False)
    pending = Pending(build_id="main", name="Main", version="2.0.0", mode="fresh", skin="skin.estuary",
                      binary_addons=[], enable=[])  # fmt: skip

    def retry(fs, paths, ops, km):
        write_pending(fs, paths, Pending(**dict(vars(pending), attempts=1)))
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(router, "retry_setup", retry)
    run("maint", op="finish_setup")
    assert messages() == [GENERIC] and NOTHING_TO_FINISH not in messages()
    assert any("Traceback" in line and "UnicodeDecodeError" in line for line in errors_logged())
    assert (10000, "vagval.firstrun") not in fakes.window_props


@pytest.mark.parametrize("state", ["nothing", "damaged_pending", "damaged_record"])
def test_finish_setup_with_nothing_to_finish_never_calls_retry_setup(fakes, monkeypatch, state):
    if state == "damaged_pending":  # reads as no marker, as retry_setup reads it
        put(wizard_paths().pending, b"not json")
    elif state == "damaged_record":
        put(wizard_paths().record, b"{}")
    calls = fake_retry(monkeypatch)
    run("maint", op="finish_setup")
    assert calls == [] and messages() == [NOTHING_TO_FINISH]
    assert fakes.opener.requests == [] and messages("notification") == []
    assert (10000, "vagval.firstrun") not in fakes.window_props


@pytest.mark.parametrize("state", ["pending", "gave_up", "incomplete_record", "complete_record"])
def test_finish_setup_runs_for_any_marker_or_record(fakes, monkeypatch, state):
    pending = Pending(build_id="main", name="Main", version="2.0.0", mode="fresh", skin="skin.estuary",
                      binary_addons=[], enable=[])  # fmt: skip
    if state == "pending":
        write_pending(LocalFS(), wizard_paths(), pending)
    elif state == "gave_up":
        write_json(LocalFS(), os.path.join(wizard_paths().data, GAVE_UP_FILE), vars(pending))
    else:
        write_rec(complete=state == "complete_record")  # retry_setup rebuilds a marker from the record
    calls = fake_retry(monkeypatch)
    run("maint", op="finish_setup")
    assert len(calls) == 1 and NOTHING_TO_FINISH not in messages()


def test_finish_setup_end_to_end(fakes):
    write_rec(complete=False)
    pending = Pending(build_id="main", name="Main", version="2.0.0", mode="fresh", skin="skin.estuary",
                      binary_addons=[], enable=[])  # fmt: skip
    write_pending(LocalFS(), wizard_paths(), pending)
    run("maint", op="finish_setup")
    assert [d["heading"] for d in dialogs("ok")] == ["Build Main v2.0.0 ready"]  # the summary retry_setup shows
    assert messages("notification") == ["Finishing build setup\u2026"]
    assert read_record(LocalFS(), wizard_paths()).complete is True
    assert not os.path.exists(wizard_paths().pending)


def test_an_unknown_maintenance_op_does_nothing(fakes):
    run("maint", op="defrag")
    assert fakes.dialogs == []


# ---- the busy lock ---------------------------------------------------------------------------------

LOCK = (10000, "vagval.firstrun")
SETUP_RUNNING = "Build setup is already running \u2014 wait for it to finish."
BUSY = "The wizard is busy \u2014 wait for it to finish."


def nothing_may_run(monkeypatch):
    def must_not_run(*args, **kwargs):
        raise AssertionError("ran while the wizard was busy")

    for name in ("install_build", "restore_backup", "make_backup", "retry_setup"):
        monkeypatch.setattr(router, name, must_not_run)


ACTIONS = {
    "install": dict(action="install", id="main", version="2.0.0", mode="fresh"),
    "restore": dict(action="restore"),  # path filled in by the test
    "backup_now": dict(action="backup_now"),
    "finish_setup": dict(action="maint", op="finish_setup"),
}


@pytest.mark.parametrize("holder, message", [("install", BUSY), ("firstrun", SETUP_RUNNING), ("other", BUSY)])
@pytest.mark.parametrize("name", sorted(ACTIONS))
def test_every_action_refuses_to_start_while_the_wizard_is_busy(fakes, monkeypatch, name, holder, message):
    nothing_may_run(monkeypatch)
    serve_catalog(entry(id="main"))
    write_rec(complete=False)
    params = dict(ACTIONS[name])
    if name == "restore":
        params["path"] = make_backup_zip()
    fakes.window_props[LOCK] = holder
    run(params.pop("action"), **params)
    assert messages() == [message] and messages("yesno") == [] and fakes.progress == []
    assert fakes.opener.requests == [] and not fakes.force_closed
    assert fakes.window_props[LOCK] == holder  # still the other one's


def lock_seen_by(monkeypatch, name, result):
    seen = []

    def work(*args, **kwargs):
        seen.append(STATE.window_props.get(LOCK))
        return result

    monkeypatch.setattr(router, name, work)
    return seen


@pytest.mark.parametrize("name, func, result", [
    ("install", "install_build", InstallOutcome(False, "cancelled")),
    ("restore", "restore_backup", InstallOutcome(False, "invalid_backup")),
    ("backup_now", "make_backup", "/b/manual-20261021-093000.zip"),
])  # fmt: skip
def test_install_restore_and_backup_hold_the_lock_while_they_run(fakes, monkeypatch, name, func, result):
    serve_catalog(entry(id="main"))
    seen = lock_seen_by(monkeypatch, func, result)
    params = dict(ACTIONS[name])
    if name == "restore":
        params["path"] = make_backup_zip()
    run(params.pop("action"), **params)
    assert seen == ["install"] and LOCK not in fakes.window_props


@pytest.mark.parametrize("name, func", [
    ("install", "install_build"), ("restore", "restore_backup"), ("backup_now", "make_backup"),
])  # fmt: skip
def test_the_lock_is_released_when_an_action_fails(fakes, monkeypatch, name, func):
    serve_catalog(entry(id="main"))

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(router, func, broken)
    params = dict(ACTIONS[name])
    if name == "restore":
        params["path"] = make_backup_zip()
    run(params.pop("action"), **params)
    assert messages() == [GENERIC] and LOCK not in fakes.window_props


def test_a_declined_install_releases_the_lock(fakes):
    serve_catalog(entry(id="main"))
    fakes.yesno_answers([False])
    run("install", id="main", version="2.0.0", mode="fresh")
    assert LOCK not in fakes.window_props


# ---- about -----------------------------------------------------------------------------------------


def test_about(fakes, fake_conditions):
    fake_conditions({"System.Platform.Windows"})
    fakes.kodi_version("21.2.0")
    route(argv("about"))
    assert fakes.items == [
        "VAGVAL Wizard v2.0.0", "Kodi 21 (21.2.0) on Windows", "Builds and source: github.com/vagvalas/repo.vagval",
    ]  # fmt: skip


# ---- the startup service ---------------------------------------------------------------------------


def fake_first_start(monkeypatch, effect=None):
    calls = []

    def first_start(fs, paths, ops, km, restore):
        calls.append({"paths": paths, "lock": STATE.window_props.get((10000, "vagval.firstrun")), "km": km,
                      "restore": restore, "ops": ops})  # fmt: skip
        if effect is not None:
            raise effect
        return None

    monkeypatch.setattr(router, "run_first_start", first_start)
    return calls


def test_service_runs_first_start_under_the_lock(fakes, monkeypatch):
    calls = fake_first_start(monkeypatch)
    service_main()
    assert len(calls) == 1 and calls[0]["paths"] == wizard_paths() and calls[0]["lock"] == "firstrun"
    assert (10000, "vagval.firstrun") not in fakes.window_props
    assert "plugin.video.seren" in calls[0]["km"]
    assert fakes.waits == []  # it runs once and returns: no monitor loop


@pytest.mark.parametrize("holder", ["firstrun", "install"])
def test_service_skips_first_start_while_the_wizard_is_busy(fakes, monkeypatch, holder):
    calls = fake_first_start(monkeypatch)
    put(wizard_paths().pending, b"{}")
    fakes.window_props[(10000, "vagval.firstrun")] = holder
    service_main()
    assert calls == [] and fakes.window_props[(10000, "vagval.firstrun")] == holder
    assert fakes.dialogs == [] and fakes.opener.requests == []  # does nothing at all, not even fetch the keepmap
    assert any("busy" in line for line in fakes.logs)


def test_service_with_nothing_to_do_makes_no_network_call(fakes):
    service_main()
    assert fakes.opener.requests == [] and fakes.dialogs == []


def test_service_fetches_the_keepmap_only_for_setup_work(fakes, monkeypatch):
    fake_first_start(monkeypatch)
    put(wizard_paths().pending, b"{}")
    service_main()
    assert fakes.opener.requests == [KEEPMAP_URL]


def test_service_finishes_a_pending_install(fakes):
    write_rec(complete=False)
    pending = Pending(build_id="main", name="Main", version="2.0.0", mode="fresh", skin="skin.estuary",
                      binary_addons=[], enable=[], applied_at="2026-10-20 10:00:00")  # fmt: skip
    write_pending(LocalFS(), wizard_paths(), pending)
    service_main()
    assert [d["heading"] for d in dialogs("ok")] == ["Build Main v2.0.0 ready"]
    assert read_record(LocalFS(), wizard_paths()).complete is True


def test_service_errors_are_logged_with_a_generic_message(fakes, monkeypatch):
    fake_first_start(monkeypatch, OSError("cannot read pending.json"))
    write_rec()
    serve_catalog(entry(id="main", version="2.1.0"))
    service_main()
    assert messages() == [GENERIC]
    assert any("Traceback" in line and "pending.json" in line for line in errors_logged())
    assert (10000, "vagval.firstrun") not in fakes.window_props
    assert messages("notification") == ["Update available: Main v2.1.0"]  # the update check still ran


def test_service_restore_closes_kodi(fakes, monkeypatch):
    calls = fake_first_start(monkeypatch)
    restored = []
    monkeypatch.setattr(router, "restore_backup", lambda install_env, zip_path: restored.append(
        (install_env.paths, zip_path)) or InstallOutcome(True, backup=zip_path))  # fmt: skip
    service_main()
    calls[0]["restore"]("/backups/auto-20261020-100000.zip")
    assert restored == [(wizard_paths(), "/backups/auto-20261020-100000.zip")]
    assert messages() == [] and fakes.force_closed


def test_service_restore_that_fails_says_why(fakes, monkeypatch):
    calls = fake_first_start(monkeypatch)
    monkeypatch.setattr(router, "restore_backup",
                        lambda *args: InstallOutcome(False, "invalid_backup", "not a zip"))  # fmt: skip
    service_main()
    calls[0]["restore"]("/backups/auto.zip")
    assert messages() == ["This backup can't be restored on this Kodi.[CR]not a zip"] and not fakes.force_closed


def test_service_notifies_an_update_once_a_day(fakes, monkeypatch):
    fake_first_start(monkeypatch)
    write_rec()
    serve_catalog(entry(id="main", version="2.1.0"))
    service_main()
    assert dialogs("notification") == [
        {"kind": "notification", "heading": "VAGVAL Wizard", "message": "Update available: Main v2.1.0"}
    ]
    state = read_json(LocalFS(), wizard_paths().settings_state)
    datetime.datetime.fromisoformat(state["last_update_check"])
    service_main()
    assert fakes.opener.requests == [CATALOG_URL] and len(dialogs("notification")) == 1


def test_service_checks_again_after_a_day(fakes, monkeypatch):
    fake_first_start(monkeypatch)
    write_rec()
    serve_catalog(entry(id="main", version="2.1.0"))
    day_ago = (datetime.datetime.now() - datetime.timedelta(hours=25)).replace(microsecond=0).isoformat()
    write_json(LocalFS(), wizard_paths().settings_state, {"last_update_check": day_ago, "other": 1})
    service_main()
    assert messages("notification") == ["Update available: Main v2.1.0"]
    assert read_json(LocalFS(), wizard_paths().settings_state)["other"] == 1


@pytest.mark.parametrize("last", [None, 5, "garbage"])
def test_service_reads_a_damaged_last_check_as_never(fakes, monkeypatch, last):
    fake_first_start(monkeypatch)
    write_rec()
    serve_catalog(entry(id="main", version="2.1.0"))
    write_json(LocalFS(), wizard_paths().settings_state, {"last_update_check": last})
    service_main()
    assert messages("notification") == ["Update available: Main v2.1.0"]


def test_service_update_check_only_within_this_kodi(fakes, monkeypatch):
    fake_first_start(monkeypatch)
    write_rec()
    serve_catalog(entry(id="main", version="3.0.0", kodi="22"))
    service_main()
    assert dialogs("notification") == []


def test_service_offline_update_check_is_silent_and_waits_a_day(fakes, monkeypatch):
    fake_first_start(monkeypatch)
    write_rec()
    serve_error()
    service_main()
    service_main()
    assert fakes.dialogs == [] and fakes.opener.requests == [CATALOG_URL]


def test_service_without_a_build_checks_nothing(fakes, monkeypatch):
    fake_first_start(monkeypatch)
    serve_catalog(entry(id="main", version="2.1.0"))
    service_main()
    assert fakes.opener.requests == [] and fakes.dialogs == []


# ---- strings ---------------------------------------------------------------------------------------


def test_every_string_id_the_ui_uses_is_in_strings_po():
    ids = {value for name, value in vars(ui.S).items() if not name.startswith("_")}
    assert ids and all(30000 <= value < 31000 for value in ids)
    assert len(ids) == len([name for name in vars(ui.S) if not name.startswith("_")])  # no id used twice
    missing = sorted(value for value in ids if not STATE.localized(value))
    assert missing == []


def test_strings_po_has_no_duplicate_ids():
    with open(STRINGS_PO, encoding="utf-8") as fh:
        contexts = [line.strip() for line in fh if line.startswith("msgctxt")]
    assert len(contexts) == len(set(contexts))
