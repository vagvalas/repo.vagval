"""The wizard's screens, router and startup service (vagval/kodi/router.py and ui.py) against the fake Kodi.

Labels and dialog texts are checked as the user reads them: the fake xbmcaddon reads the addon's strings.po, so
these tests also pin the string ids. The network is STATE.opener (a FakeOpener), and force_close only records.
"""

import datetime
import json
import os
import runpy
import sys
import xml.etree.ElementTree as ET
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest

from fakestate import ADDON_DIR, SETTINGS_XML, STATE, STRINGS_PO
from helpers import make_profile, read
from vagval import KEEPMAP_URL, VERSION
from vagval.core.apply import ApplyReport
from vagval.core.firstrun import GAVE_UP_FILE, FirstRunResult, UnfinishedApply
from vagval.core.fs import LocalFS
from vagval.core.installer import NOW_FORMAT, InstallOutcome
from vagval.core.package import PackageError
from vagval.core.record import (
    Applying,
    InstallRecord,
    Pending,
    WizardPaths,
    read_json,
    read_record,
    write_applying,
    write_json,
    write_pending,
    write_record,
)
from vagval.kodi import env, router, ui
from vagval.kodi.router import route, service_main
from vagval.kodi.ui import load_keepmap

MB = 1024 * 1024
BASE = "plugin://plugin.program.vagval/"
ADDON_XML = os.path.join(ADDON_DIR, "addon.xml")
GENERIC = "Something went wrong. The details are in the Kodi log."
CLOSES = "[CR]Kodi will close by itself when it finishes."  # what every install or restore question adds
REOPEN = " Open Kodi again to finish."  # ...and, anywhere but on LibreELEC and CoreELEC, this
RESTORE_QUESTION = "Restore this backup? Your current setup is replaced." + CLOSES
LIBREELEC = 'NAME="LibreELEC"\nID=libreelec\nVERSION_ID="12.0"\n'
UNFINISHED = "The last reset didn't finish. Restart Kodi \u2014 it will offer to restore your backup."


pytestmark = pytest.mark.usefixtures("wizard")  # tests/kodi/conftest.py: the fake network, force_close recorded


# ---- helpers ---------------------------------------------------------------------------------------


def argv(action="", handle="1", **params):
    """sys.argv as Kodi passes it; an action that is not a screen runs with handle -1 like a clicked item."""
    query = [("action", action)] + sorted(params.items())
    return [BASE, handle, "?" + urlencode(query)]


def run(action, **params):
    route(argv(action, handle="-1", **params))


def serve_error():
    STATE.opener.fail(KEEPMAP_URL)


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


def test_home_shows_finish_setup_when_incomplete(fakes):
    write_rec(complete=False)
    route(argv(""))
    assert fakes.items[0] == "Finish setup"


def test_bundled_keepmap_used_when_offline(fakes):
    serve_error()
    assert "plugin.video.seren" in load_keepmap(fakes.opener)


def test_the_last_fetched_keepmap_is_cached_for_offline_use(fakes):
    published = b'{"schema": 1, "addons": {"plugin.video.only": {"store": "xml", "settings": ["token"]}}}'
    fakes.opener.serve(KEEPMAP_URL, published)
    assert list(load_keepmap(fakes.opener)) == ["plugin.video.only"]
    assert read(os.path.join(wizard_paths().cache, "keepmap.json")) == published
    serve_error()
    assert list(load_keepmap(fakes.opener)) == ["plugin.video.only"]  # the cached copy, not the bundled one


def test_addon_xml_requirements():
    x = ET.parse(ADDON_XML).getroot()
    assert x.get("version") == "2.0.2" and {(i.get("addon"), i.get("version")) for i in x.iter("import")} == {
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


def test_addon_xml_is_2_0_2_for_presets():
    root = ET.parse(ADDON_XML).getroot()
    assert (root.get("id"), root.get("version")) == ("plugin.program.vagval", "2.0.2") and VERSION == "2.0.2"
    assert {(i.get("addon"), i.get("version")) for i in root.iter("import")} == {
        ("xbmc.python", "3.0.1"), ("script.module.certifi", "2023.5.7")}
    meta = root.find("extension[@point='xbmc.addon.metadata']")
    assert meta.find("summary[@lang='en_GB']").text == "Install VAGVAL presets on Kodi 20, 21 and 22"
    assert meta.find("summary[@lang='el_GR']").text.startswith("Εγκατάσταση προρυθμίσεων VAGVAL")
    assert "presets instead of builds" in meta.find("news").text


# ---- routing ---------------------------------------------------------------------------------------


SEPARATOR = "\u2014" * 12
FULL_RESET = "[COLOR red]FULL reset (keeps only the repo and the wizard)[/COLOR]"


def test_home_menu_without_a_preset(fakes):
    route([BASE, "1", ""])
    assert fakes.items == [
        "Presets", "DNS check", "Backup / Restore", "Maintenance", "About", SEPARATOR, FULL_RESET,
    ]  # fmt: skip
    assert fakes.opener.requests == []  # without an installed preset the home screen makes no network call
    assert ended() == [(1, True)]


def test_home_menu_links(fakes):
    route(argv("home"))
    links = {entry["label"]: (params_of(entry["url"]), entry["folder"]) for entry in fakes.listing}
    assert links["Presets"] == ({"action": "presets"}, True)
    assert links["DNS check"] == ({"action": "dns"}, False)
    assert links["Backup / Restore"] == ({"action": "backups"}, True)
    assert links["Maintenance"] == ({"action": "maintenance"}, True)
    assert links["About"] == ({"action": "about"}, True)
    assert links[SEPARATOR] == ({"action": "noop"}, False)
    assert links[FULL_RESET] == ({"action": "full_reset"}, False)
    assert all(entry["url"].startswith(BASE + "?") for entry in fakes.listing)


def test_unknown_action_does_nothing(fakes):
    route(argv("format_the_disk"))
    assert ended() == [(1, False)] and fakes.dialogs == []  # Kodi is not left waiting for a listing


def test_an_action_never_lists_anything(fakes, monkeypatch):
    seen = capture_restore(monkeypatch)
    route(argv("restore", handle="-1", path=make_backup_zip()))
    assert seen and fakes.plugin_calls == []


def test_inert_items_do_nothing_when_clicked(fakes):
    route(argv("about"))
    noop = fakes.listing[0]["url"]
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


def test_home_finish_setup_links_to_maintenance(fakes):
    put(wizard_paths().pending, b"{}")
    route(argv(""))
    assert fakes.items[0] == "Finish setup"
    assert params_of(item("Finish setup")["url"]) == {"action": "maint", "op": "finish_setup"}


@pytest.mark.parametrize("state", ["gave_up", "failed_binaries"])
def test_home_finish_setup_for_a_given_up_or_partial_setup(fakes, state):
    if state == "gave_up":
        write_rec()
        put(os.path.join(wizard_paths().data, GAVE_UP_FILE), b"{}")
    else:
        write_rec(failed_binaries=["inputstream.adaptive"])
    route(argv(""))
    assert fakes.items[0] == "Finish setup"


def test_home_has_no_finish_setup_when_complete(fakes):
    write_rec()
    route(argv(""))
    assert "Finish setup" not in fakes.items


# ---- the install environment and how an outcome is told ---------------------------------------------


def capture_restore(monkeypatch, outcome=None):
    seen = {}

    def fake_restore(install_env, backup_zip):
        seen.update(env=install_env, backup=backup_zip)
        return outcome or InstallOutcome(True, backup=backup_zip)

    monkeypatch.setattr(router, "restore_backup", fake_restore)
    return seen


def run_restore():
    run("restore", path=make_backup_zip())


def test_the_install_env(fakes, monkeypatch):
    seen = capture_restore(monkeypatch)
    disk = []
    monkeypatch.setattr(env, "free_bytes", lambda path: disk.append(path) or 12345)
    fakes.kodi_version("21.1.0")
    run_restore()
    install_env = seen["env"]
    assert install_env.paths == wizard_paths() and install_env.kodi_version == "21.1.0"
    assert install_env.free_bytes() == 12345 and disk == [env.home_path()]
    assert install_env.opener is fakes.opener and "plugin.video.seren" in install_env.km
    assert install_env.temp == fakes.temp  # what a reset empties: Kodi's temp folder
    datetime.datetime.strptime(install_env.now(), NOW_FORMAT)


def test_the_progress_ui(fakes, monkeypatch):
    seen = capture_restore(monkeypatch)
    run_restore()
    progress_ui = seen["env"].ui
    progress_ui.progress("check", 40)
    progress_ui.progress("check", 40)  # the same again: no new update
    progress_ui.progress("install", 100)
    updates = [args for event, args in fakes.progress if event == "update"]
    assert updates[-2:] == [(40, "Checking\u2026"), (100, "Installing\u2026")]
    assert progress_ui.cancelled() is False
    fakes.progress_cancelled = True
    assert progress_ui.cancelled() is True
    fakes.progress_cancelled = False
    fakes.abort_requested = True
    assert progress_ui.cancelled() is True
    assert not [name for name in dir(progress_ui) if name.startswith("confirm")]


REASONS = [
    ("unfinished_install", UNFINISHED),
    ("kodi_version", "This preset isn't made for your Kodi version."),
    ("no_space", "There isn't enough free space for the backup."),
    ("cancelled", "Cancelled. Nothing was changed."),
    ("backup_failed", "The automatic backup couldn't be made, so nothing was changed."),
    ("logins_unreadable", "A login store couldn't be read, so nothing was changed. Try again in a moment."),
    ("save_failed", "The wizard couldn't save its own data, so nothing was changed."),
    ("invalid_backup", "This backup can't be restored on this Kodi."),
    ("brand_new_reason", "It failed (brand_new_reason)."),
]


@pytest.mark.parametrize("reason, sentence", REASONS)
def test_every_failure_reason_has_a_sentence_and_shows_the_detail(fakes, monkeypatch, reason, sentence):
    capture_restore(monkeypatch, InstallOutcome(False, reason, "first cause\nsecond cause"))
    run_restore()
    assert messages() == [sentence + "[CR]first cause[CR]second cause"]
    assert fakes.force_closed is False


def test_a_failure_without_detail_is_the_sentence_alone(fakes, monkeypatch):
    capture_restore(monkeypatch, InstallOutcome(False, "cancelled"))
    run_restore()
    assert messages() == ["Cancelled. Nothing was changed."]


@pytest.mark.parametrize("detail, addon", [
    ("plugin.video.fenlight: cannot read the settings database: database is locked", "plugin.video.fenlight"),
    ("[Errno 13] Permission denied: '/k/userdata/addon_data/plugin.video.seren/settings.xml'", "plugin.video.seren"),
    ("C:\\Kodi\\userdata\\addon_data\\plugin.video.umbrella\\settings.xml: I/O error", "plugin.video.umbrella"),
])  # fmt: skip
def test_unreadable_logins_name_the_addon(fakes, monkeypatch, detail, addon):
    capture_restore(monkeypatch, InstallOutcome(False, "logins_unreadable", detail, backup="/b/auto.zip"))
    run_restore()
    assert messages() == ["The logins of %s couldn't be read, so nothing was changed. Close %s and try again.[CR]%s" % (addon, addon, detail)]


def test_a_long_detail_is_cut_to_ten_lines(fakes, monkeypatch):
    detail = "\n".join("problem %d" % n for n in range(1, 16))
    capture_restore(monkeypatch, InstallOutcome(False, "invalid_backup", detail))
    run_restore()
    shown = messages()[0].split("[CR]")
    assert shown[1:] == ["problem %d" % n for n in range(1, 11)] + ["\u2026and 5 more"]


def warnings_logged():
    return [message for level, message in STATE.log_records if level == 2]  # xbmc.LOGWARNING


def test_success_logs_the_locked_files_and_warnings_and_shows_nothing(fakes, monkeypatch):
    report = ApplyReport(locked=["C:/k/addons/x/x.dll", "C:/k/userdata/Database/Addons33.db-wal"], db_written=True,
                         emptied=["C:/k/userdata/Database/MyVideos131.db"])  # fmt: skip
    detail = "cannot remove the applying marker: k"
    capture_restore(monkeypatch, InstallOutcome(True, detail=detail, report=report))
    run_restore()
    assert messages() == [] and fakes.force_closed
    logged = "\n".join(warnings_logged())
    for line in ("cannot remove the applying marker: k", "C:/k/addons/x/x.dll", "C:/k/userdata/Database/Addons33.db-wal"):
        assert line in logged
    assert "MyVideos131.db" not in logged  # an emptied database is expected: logged, but not as a warning
    assert any("C:/k/userdata/Database/MyVideos131.db" in line for level, line in fakes.log_records if level == 1)


def test_success_without_warnings_only_closes(fakes, monkeypatch):
    report = ApplyReport(locked=[], db_written=True)
    capture_restore(monkeypatch, InstallOutcome(True, report=report))
    run_restore()
    assert messages() == [] and fakes.force_closed and warnings_logged() == []


@pytest.mark.parametrize("outcome, sentence", [
    (InstallOutcome(False, "apply_failed_restored", "OSError: locked", backup="/b/auto.zip"),
     "The reset failed, so your previous setup was put back. Kodi will now close to finish restoring it."),
    (InstallOutcome(False, "apply_failed", "OSError: locked", backup="/b/auto.zip"),
     "The backup couldn't be restored. Kodi will now close; when it starts again it will offer the backup again."),
])  # fmt: skip
def test_a_failed_apply_closes_kodi(fakes, monkeypatch, outcome, sentence):
    capture_restore(monkeypatch, outcome)
    run_restore()
    assert messages() == [sentence + REOPEN + "[CR]OSError: locked"] and fakes.force_closed


def test_a_failed_apply_on_ios_adds_the_reopen_hint_before_the_detail(fakes, monkeypatch, fake_conditions):
    fake_conditions({"System.Platform.IOS"})
    capture_restore(monkeypatch, InstallOutcome(False, "apply_failed_restored", "OSError: locked", backup="/b.zip"))
    run_restore()
    assert messages()[0].endswith("restoring it." + REOPEN + "[CR]OSError: locked")


def test_an_unexpected_restore_error_is_logged_not_shown(fakes, monkeypatch):
    def broken(*args):
        raise RuntimeError("free_bytes exploded")

    monkeypatch.setattr(router, "restore_backup", broken)
    run_restore()
    assert messages() == [GENERIC] and not fakes.force_closed
    assert any("Traceback" in line and "free_bytes exploded" in line for line in errors_logged())
    assert fakes.progress[-1] == ("close", ())


def test_settings_xml():
    root = ET.parse(SETTINGS_XML).getroot()
    assert root.get("version") == "1"
    assert [c.get("id") for c in root.iter("category")] == ["updates", "advanced"]
    assert [s.get("id") for s in root.iter("setting")] == ["repo_check", "presets_url"]  # the keep_* toggles are gone
    repo_check, presets = root.iter("setting")
    assert repo_check.get("type") == "boolean" and repo_check.findtext("default") == "true"
    assert repo_check.findtext("level") == "0" and repo_check.find("visible") is None
    assert presets.get("type") == "string" and presets.get("label") == "30006"
    assert presets.findtext("default") == "https://vagval.com/repo.vagval/presets/presets.json"
    assert presets.findtext("level") == "4" and presets.findtext("visible") == "false"
    assert presets.find("./constraints/allowempty").text == "true"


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
    assert newest == {"action": "backup_open", "path": os.path.join(backups, "manual-20261021-093000.zip")}


def test_each_backup_row_has_a_delete_context_menu_item(fakes):
    put(os.path.join(wizard_paths().backups, "manual-20261021-093000.zip"))
    route(argv("backups"))
    assert fakes.listing[0]["context"] == []  # Make a backup now
    (label, builtin), = fakes.listing[1]["context"]
    assert label == "Delete" and builtin.startswith("RunPlugin(") and builtin.endswith(")")
    assert params_of(builtin[len("RunPlugin("):-1]) == {"action": "backup_delete", "name": "manual-20261021-093000.zip"}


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


def put_backups(*names):
    paths = [os.path.join(wizard_paths().backups, name) for name in names]
    for path in paths:
        put(path)
        put(path + ".logins.json", b"{}")
    return paths


ROW = "manual \u00b7 2026-10-21 09:30 \u00b7 1 MB"
DELETE_QUESTION = "Delete this backup? This can't be undone."


def test_selecting_a_backup_offers_restore_and_delete(fakes):
    (path,) = put_backups("manual-20261021-093000.zip")
    run("backup_open", path=path)
    (dialog,) = dialogs("select")
    assert (dialog["heading"], dialog["options"]) == (ROW, ["Restore", "Delete"])
    assert dialogs("yesno") == [] and os.path.exists(path)  # cancelled: nothing happens


def test_selecting_restore_asks_and_restores_as_before(fakes, monkeypatch):
    (path,) = put_backups("manual-20261021-093000.zip")
    seen = capture_restore(monkeypatch)
    fakes.select_answers = [0]
    fakes.yesno_answers([True])
    run("backup_open", path=path)
    assert messages("yesno") == [RESTORE_QUESTION + REOPEN] and seen["backup"] == path


def test_selecting_delete_asks_then_deletes_the_zip_and_its_sidecar(fakes):
    keep, gone = put_backups("auto-20261020-100000.zip", "manual-20261021-093000.zip")
    fakes.select_answers = [1]
    fakes.yesno_answers([True])
    run("backup_open", path=gone)
    assert messages("yesno") == [DELETE_QUESTION]
    assert not os.path.exists(gone) and not os.path.exists(gone + ".logins.json")
    assert os.path.exists(keep) and os.path.exists(keep + ".logins.json")
    assert messages("notification") == ["Backup deleted."] and "Container.Refresh" in fakes.builtins
    assert STATE.window_props.get((10000, "vagval.firstrun")) is None  # the lock is released


def test_declining_the_delete_question_keeps_the_backup(fakes):
    (path,) = put_backups("manual-20261021-093000.zip")
    fakes.select_answers = [1]
    fakes.yesno_answers([False])
    run("backup_open", path=path)
    assert os.path.exists(path) and messages("notification") == []


def test_the_context_menu_delete_runs_the_same_path(fakes):
    (path,) = put_backups("manual-20261021-093000.zip")
    fakes.yesno_answers([True])
    run("backup_delete", name="manual-20261021-093000.zip")
    assert messages("yesno") == [DELETE_QUESTION] and not os.path.exists(path)
    assert messages("notification") == ["Backup deleted."] and "Container.Refresh" in fakes.builtins


def test_delete_waits_for_the_wizard(fakes):
    (path,) = put_backups("manual-20261021-093000.zip")
    fakes.window_props[(10000, "vagval.firstrun")] = "install"
    run("backup_delete", name="manual-20261021-093000.zip")
    assert messages() == ["The wizard is busy \u2014 wait for it to finish."] and os.path.exists(path)
    assert messages("yesno") == []


def test_the_backup_an_unfinished_reset_needs_is_not_deleted_and_nothing_is_asked(fakes):
    (path,) = put_backups("full-20261021-093000.zip")
    write_applying(LocalFS(), wizard_paths(), Applying("full-reset", "20261021-093000", path, "2026-10-21 09:30:00"))
    fakes.yesno_answers([True])
    run("backup_delete", name="full-20261021-093000.zip")
    assert messages() == ["This backup is needed to recover an unfinished reset, so it can't be deleted now."]
    assert messages("yesno") == []  # told at once, never asked "Delete this backup?" first
    assert os.path.exists(path) and os.path.exists(path + ".logins.json") and messages("notification") == []


def test_a_sidecar_that_cannot_be_deleted_is_logged(fakes):
    (path,) = put_backups("manual-20261021-093000.zip")
    fakes.undeletable.add(path + ".logins.json")
    fakes.yesno_answers([True])
    run("backup_delete", name="manual-20261021-093000.zip")
    assert not os.path.exists(path) and messages("notification") == ["Backup deleted."]
    warnings = [line for level, line in fakes.log_records if level == 2]  # xbmc.LOGWARNING
    assert any(path + ".logins.json" in line for line in warnings), warnings


@pytest.mark.parametrize("name", ["", "../x.zip", "notes.txt", "manual-20261021-093000.zip.logins.json",
                                  "manual-20991231-000000.zip"])
def test_delete_takes_only_listed_backup_names(fakes, name):
    (path,) = put_backups("manual-20261021-093000.zip")
    fakes.yesno_answers([True])
    run("backup_delete", name=name)
    assert messages() == ["That backup isn't there any more."] and os.path.exists(path) and messages("yesno") == []


def test_opening_a_backup_that_is_gone_says_so(fakes):
    run("backup_open", path=os.path.join(wizard_paths().backups, "manual-20261021-093000.zip"))
    assert messages() == ["That backup isn't there any more."] and dialogs("select") == []


def test_restore_asks_first(fakes, monkeypatch):
    path = make_backup_zip()
    monkeypatch.setattr(router, "restore_backup", lambda *args: pytest.fail("restored without asking"))
    fakes.yesno_answers([False])
    run("restore", path=path)
    assert messages("yesno") == [RESTORE_QUESTION + REOPEN]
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
    assert messages("yesno") == [RESTORE_QUESTION + REOPEN] and messages() == [] and fakes.force_closed


@pytest.mark.parametrize("conditions, os_release, reopen", [
    ({"System.Platform.Windows"}, "", True),
    ({"System.Platform.Android", "System.Platform.Linux"}, "", True),
    ({"System.Platform.Linux"}, 'ID="ubuntu"\n', True),
    ({"System.Platform.Linux"}, LIBREELEC, False),
    ({"System.Platform.Linux"}, "ID=coreelec\n", False),
])  # fmt: skip
def test_restore_says_to_open_kodi_again_except_where_systemd_restarts_it(fakes, fake_conditions, monkeypatch,
                                                                       conditions, os_release, reopen):  # M9
    fake_conditions(conditions)
    monkeypatch.setattr(env, "read_os_release", lambda: os_release)
    path = make_backup_zip()
    monkeypatch.setattr(router, "restore_backup", lambda install_env, zip_path: InstallOutcome(True, backup=zip_path))
    run("restore", path=path)
    assert messages("yesno") == [RESTORE_QUESTION + (REOPEN if reopen else "")]


def test_a_failed_apply_on_libreelec_says_kodi_closes_but_not_to_open_it(fakes, monkeypatch, fake_conditions):
    fake_conditions({"System.Platform.Linux"})
    monkeypatch.setattr(env, "read_os_release", lambda: LIBREELEC)
    capture_restore(monkeypatch, InstallOutcome(False, "apply_failed_restored", "OSError: locked", backup="/b.zip"))
    run_restore()
    assert messages()[0].endswith("restoring it.[CR]OSError: locked") and fakes.force_closed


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
    assert messages() == [sentence + (REOPEN if closes else "") + "[CR]" + outcome.detail]
    assert fakes.force_closed is closes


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
        "Finish setup", "Check for addon updates when Kodi starts: On",
    ]  # fmt: skip
    ops = [params_of(entry["url"]) for entry in fakes.listing]
    assert ops == [{"action": "maint", "op": op} for op in (
        "cache", "packages", "thumbnails", "viewlog", "copylog", "finish_setup", "repo_check")]  # fmt: skip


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
    assert messages() == ["Freed 1.0 MB.[CR]Kodi will now close so thumbnails can rebuild." + REOPEN]
    assert fakes.force_closed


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


NOTHING_TO_FINISH = "There's nothing to finish setting up."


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
    assert [d["heading"] for d in dialogs("ok")] == ["Main v2.0.0 ready"]  # the summary retry_setup shows
    assert messages("notification") == ["Finishing setup\u2026"]
    assert read_record(LocalFS(), wizard_paths()).complete is True
    assert not os.path.exists(wizard_paths().pending)


def test_an_unknown_maintenance_op_does_nothing(fakes):
    run("maint", op="defrag")
    assert fakes.dialogs == []


# ---- the busy lock ---------------------------------------------------------------------------------

LOCK = (10000, "vagval.firstrun")
SETUP_RUNNING = "Setup is already running \u2014 wait for it to finish."
BUSY = "The wizard is busy \u2014 wait for it to finish."


def nothing_may_run(monkeypatch):
    def must_not_run(*args, **kwargs):
        raise AssertionError("ran while the wizard was busy")

    for name in ("restore_backup", "make_backup", "retry_setup"):
        monkeypatch.setattr(router, name, must_not_run)


ACTIONS = {
    "restore": dict(action="restore"),  # path filled in by the test
    "backup_now": dict(action="backup_now"),
    "finish_setup": dict(action="maint", op="finish_setup"),
}


@pytest.mark.parametrize("holder, message", [("install", BUSY), ("firstrun", SETUP_RUNNING), ("other", BUSY)])
@pytest.mark.parametrize("name", sorted(ACTIONS))
def test_every_action_refuses_to_start_while_the_wizard_is_busy(fakes, monkeypatch, name, holder, message):
    nothing_may_run(monkeypatch)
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
    ("restore", "restore_backup", InstallOutcome(False, "invalid_backup")),
    ("backup_now", "make_backup", "/b/manual-20261021-093000.zip"),
])  # fmt: skip
def test_install_restore_and_backup_hold_the_lock_while_they_run(fakes, monkeypatch, name, func, result):
    seen = lock_seen_by(monkeypatch, func, result)
    params = dict(ACTIONS[name])
    if name == "restore":
        params["path"] = make_backup_zip()
    run(params.pop("action"), **params)
    assert seen == ["install"] and LOCK not in fakes.window_props


@pytest.mark.parametrize("name, func", [
    ("restore", "restore_backup"), ("backup_now", "make_backup"),
])  # fmt: skip
def test_the_lock_is_released_when_an_action_fails(fakes, monkeypatch, name, func):

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(router, func, broken)
    params = dict(ACTIONS[name])
    if name == "restore":
        params["path"] = make_backup_zip()
    run(params.pop("action"), **params)
    assert messages() == [GENERIC] and LOCK not in fakes.window_props


# ---- about -----------------------------------------------------------------------------------------


def test_about(fakes, fake_conditions):
    fake_conditions({"System.Platform.Windows"})
    fakes.kodi_version("21.2.0")
    route(argv("about"))
    assert fakes.items == [
        "VAGVAL Wizard v2.0.2", "Kodi 21 (21.2.0) on Windows", "Presets and source: github.com/vagvalas/repo.vagval",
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
    assert [d["heading"] for d in dialogs("ok")] == ["Main v2.0.0 ready"]
    assert read_record(LocalFS(), wizard_paths()).complete is True


def test_service_errors_are_logged_with_a_generic_message(fakes, monkeypatch):
    fake_first_start(monkeypatch, OSError("cannot read pending.json"))
    write_rec()
    service_main()
    assert messages() == [GENERIC]
    assert any("Traceback" in line and "pending.json" in line for line in errors_logged())
    assert (10000, "vagval.firstrun") not in fakes.window_props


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


# ---- the check of the repositories at Kodi start -----------------------------------------------------

ALARM = "AlarmClock(vagval.repos,UpdateAddonRepos,6:00:00,silent,loop)"


def repo_builtins(fakes):
    return [b for b in fakes.builtins if "UpdateAddonRepos" in b]


def checked_hours_ago(hours, **more):
    then = datetime.datetime.now().replace(microsecond=0) - datetime.timedelta(hours=hours)
    put(wizard_paths().settings_state, json.dumps(dict(more, last_repo_check=then.isoformat())).encode())


def test_kodi_start_checks_the_repositories_and_again_every_six_hours(fakes):
    service_main()
    assert repo_builtins(fakes) == ["UpdateAddonRepos", ALARM]
    assert fakes.dialogs == [] and fakes.waits == []  # says nothing, and leaves nothing running
    last = datetime.datetime.fromisoformat(read_json(LocalFS(), wizard_paths().settings_state)["last_repo_check"])
    assert abs(datetime.datetime.now() - last) < datetime.timedelta(minutes=1)


@pytest.mark.parametrize("hours, builtins", [(1, [ALARM]), (7, ["UpdateAddonRepos", ALARM])])
def test_a_start_soon_after_the_last_check_only_sets_the_timer(fakes, hours, builtins):
    checked_hours_ago(hours)
    service_main()
    assert repo_builtins(fakes) == builtins


@pytest.mark.parametrize("mode, checks", [(0, True), (1, True), (2, False)])  # install them, only notify, never check
def test_the_users_choice_never_to_check_is_kept(fakes, mode, checks):
    fakes.kodi_settings["general.addonupdates"] = mode
    service_main()
    assert bool(repo_builtins(fakes)) is checks


def test_the_wizards_setting_switches_it_off(fakes):
    fakes.settings["repo_check"] = "false"
    service_main()
    assert repo_builtins(fakes) == []


def test_maintenance_switches_it_off_and_on(fakes):
    run("maint", op="repo_check")
    assert fakes.settings["repo_check"] == "false"
    assert fakes.builtins == ["CancelAlarm(vagval.repos,silent)", "Container.Refresh"]
    route(argv("maintenance"))
    assert fakes.items[-1] == "Check for addon updates when Kodi starts: Off"
    del fakes.builtins[:]
    run("maint", op="repo_check")
    assert fakes.settings["repo_check"] == "true"
    assert fakes.builtins == [ALARM, "Container.Refresh"]


def test_no_check_of_the_repositories_while_kodi_shuts_down(fakes):
    fakes.abort_requested = True
    service_main()
    assert repo_builtins(fakes) == []


def test_the_two_daily_checks_keep_each_others_time(fakes):
    checked_hours_ago(7, last_update_check="2026-10-20T09:00:00")
    service_main()
    assert read_json(LocalFS(), wizard_paths().settings_state)["last_update_check"] == "2026-10-20T09:00:00"


def test_a_failed_check_of_the_repositories_is_only_logged(fakes, monkeypatch):

    def broken():
        raise RuntimeError("boom")

    monkeypatch.setattr(router.kodi, "wants_addon_updates", broken)
    service_main()
    assert messages() == [] and any("boom" in line for line in errors_logged())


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


def test_router_has_no_build_screens():
    assert not {"builds", "build"} & set(router._SCREENS) and {"home", "backups", "maintenance", "about"} <= set(router._SCREENS)
    assert not {"install", "changelog", "savedata"} & set(router._ACTIONS)
    assert set(router._SCREENS) == {"home", "presets", "backups", "maintenance", "about"}
    assert set(router._ACTIONS) == {"backup_now", "restore", "maint", "noop", "preset", "retry", "full_reset", "dns", "backup_open", "backup_delete"}
