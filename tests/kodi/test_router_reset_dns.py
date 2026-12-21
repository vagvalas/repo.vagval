"""FULL reset, the DNS check, Finish setup for a waiting preset and the startup service (vagval/kodi/router.py and
ui.py) against the fake Kodi.

The tests that need the catalog or a home use tests/kodi/conftest.py's preset_env: helpers.preset_dict() (Confluence
GR v1.0.0, Kodi 21) served at PRESETS_URL, repository.vagval installed, the skin in use Confluence, every setting the
preset sets, and helpers.make_reset_home's home. bash.ws is the fake network too: BASH_ID answers the test id and
BASH_JSON the resolvers that saw its lookups; anything not served fails like a network that is down. Name lookups go
to env.lookup_host, which only records them here.
"""

import json
import os
import shutil

import pytest

from fakestate import STATE
from helpers import preset_dict
from vagval import DNS_HELP_URL, KEEPMAP_URL, PRESETS_URL
from vagval.core.dns import help_text, parse_dns_help
from vagval.core.firstrun import FirstRunResult
from vagval.core.fs import LocalFS
from vagval.core.installer import InstallOutcome
from vagval.core.presets import preset_from_dict, preset_to_dict, select_parts
from vagval.core.record import (
    Applying,
    InstallRecord,
    PresetMarker,
    read_json,
    read_preset_marker,
    read_record,
    write_applying,
    write_json,
    write_preset_marker,
    write_record,
)
from vagval.kodi import env, router, ui
from vagval.kodi.router import route, service_main

pytestmark = pytest.mark.usefixtures("wizard")  # tests/kodi/conftest.py: the fake network, force_close recorded

BASE = "plugin://plugin.program.vagval/"
BASH_ID = "https://bash.ws/id"
BASH_JSON = "https://bash.ws/dnsleak/test/8d14529a476d4e17?json"
LOCK = (10000, "vagval.firstrun")
CR = "[CR]"
BUSY = "The wizard is busy \u2014 wait for it to finish."
SETUP_RUNNING = "Setup is already running \u2014 wait for it to finish."
NOTHING_TO_FINISH = "There's nothing to finish setting up."
UNFINISHED = "The last reset didn't finish. Restart Kodi \u2014 it will offer to restore your backup."
GENERIC = "Something went wrong. The details are in the Kodi log."
FULL_RESET_AGAIN = "A backup is made first. Are you sure? Only Backup / Restore can bring it back."
CLOSES = "Kodi will close by itself when it finishes. Open Kodi again to finish."  # anywhere but LibreELEC/CoreELEC
FULL_SUMMARY = ("Removes every addon and its data, your favourites, sources, library and watched history, and every "
                "Kodi setting except audio, screen and the other device settings.")
HELPERS = "+ {count} helper addons (libraries, scrapers, artwork)"
STAYS_WIZARD = "VAGVAL Wizard and the VagVal repository"
STAYS_DEVICE = "Audio, screen and the other device settings"
READY = "Preset Confluence GR v1.0.0 is ready"
FULL_RESET_NO_BACKUP = "Are you sure? No new backup is made, so anything since your last backup can't come back."
BACKUP_Q = "Make a new backup first? Backups you already have: {count}; the newest is from {date}."
DNS_FAILED = "The DNS check couldn't run (bash.ws didn't answer). How to set Cloudflare 1.1.1.1 on {platform}:"
DNS_PROVIDER = ("You use your provider's DNS ({names}). Switch to Cloudflare 1.1.1.1 or another public DNS. How to on "
                "{platform}:")  # fmt: skip
SUBTITLE_SETTINGS = [
    "subtitles.languages", "subtitles.fontsize", "subtitles.colorpick", "subtitles.tv", "locale.subtitlelanguage",
]  # fmt: skip
UPDATE_NOTICE = "Preset Confluence GR v1.0.1 is out. Open the wizard to update."
SETUP_WAITS_OFFLINE = "You're offline. Setup continues the next time Kodi starts."
S = "2026-12-19 10:00:00"
LOGINS = {"plugin.video.fenlight": {"trakt.token": "T"}}  # a db store: it waits while the addon's database is missing


@pytest.fixture(autouse=True)
def lookups(monkeypatch):
    """The DNS check's name lookups, recorded instead of sent."""
    names = []
    monkeypatch.setattr(env, "lookup_host", lambda name: names.append(name))
    return names


def paths():
    return ui.wizard_paths()


def rows(*owners):
    """bash.ws's JSON for the test: the address it saw, one "dns" row per resolver owner, and its conclusion."""
    found = [{"ip": "94.65.1.2", "country": "GR", "country_name": "Greece", "asn": "Cosmote", "type": "ip"}]
    found += [
        {"ip": "10.0.0.%d" % n, "country": "GR", "country_name": "Greece", "asn": owner, "type": "dns"}
        for n, owner in enumerate(owners, 1)
    ]  # fmt: skip
    found.append({"ip": "", "country": "", "country_name": "", "asn": "", "type": "conclusion"})
    return json.dumps(found).encode("utf-8")


def serve_bash_ws(fakes, *owners):
    fakes.opener.serve(BASH_ID, b"8d14529a476d4e17")
    fakes.opener.serve(BASH_JSON, rows(*owners))


def dialogs(kind):
    return [d for d in STATE.dialogs if d["kind"] == kind]


def messages(kind="ok"):
    return [d["message"] for d in dialogs(kind)]


def infos():
    """The information dialogs shown (ui.show_info, never Kodi's yes/no or ok fallback)."""
    return dialogs("info")


def textviewer():
    shown = dialogs("textviewer")
    assert len(shown) == 1 and shown[0]["heading"] == "DNS check"
    return shown[0]["message"]


def bundled_help():
    with open(ui.BUNDLED_DNS_HELP, "rb") as fh:
        return parse_dns_help(fh.read())


def set_ids():
    return [r["params"]["setting"] for r in STATE.jsonrpc if r["method"] == "Settings.SetSettingValue"]


def write_marker(mode="smart", parts=("subtitles",), applied_at=S, attempts=0):
    """The preset marker Phase A leaves: Confluence GR cut down to parts."""
    preset = preset_from_dict(preset_dict())
    write_preset_marker(LocalFS(), paths(), PresetMarker(
        "confluence-gr", "Confluence GR", "1.0.0", mode, list(parts), preset_to_dict(select_parts(preset, parts)),
        applied_at=applied_at, attempts=attempts,
    ))  # fmt: skip


def write_rec(version="1.0.0"):
    write_record(LocalFS(), paths(), InstallRecord(
        build_id="confluence-gr", name="Confluence GR", version=version, kodi_min="21.0.0", kodi_max="21.89.99",
        addons=[], installed_at="2026-12-19 10:00:00", complete=True, parts=["subtitles"],
    ))  # fmt: skip


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def preset_logins_path():
    return os.path.join(paths().keep, "preset_logins.json")


def warnings_logged():
    return [message for level, message in STATE.log_records if level == 2]


def record_retries(monkeypatch):
    """router._retry_now replaced: each call records the preset id and who held the busy lock."""
    calls = []
    monkeypatch.setattr(router, "_retry_now", lambda preset_id: calls.append((preset_id, STATE.window_props.get(LOCK))))
    return calls


# ---- FULL reset ------------------------------------------------------------------------------------


def test_full_reset_asks_twice_and_names_what_goes(fakes, preset_env):
    """The first question names the addons that go (the helpers counted) and what stays; Cancel has the focus."""
    fakes.yesno_answers([True, False])
    route([BASE, "-1", "?action=full_reset"])
    assert infos() == [{
        "kind": "info", "xml": "vagval-info.xml", "heading": "FULL reset", "summary": FULL_SUMMARY + CR + CLOSES,
        "left_title": "Removed (11)",
        "left": ["plugin.video.alivegr", "plugin.video.umbrella", "Seren", "skin.confluence", HELPERS.format(count=7)],
        "right_title": "Stays (3)", "right": [STAYS_WIZARD, "This device's system addons (2)", STAYS_DEVICE],
        "buttons": ["Continue", "Cancel"], "focus": 202,
    }]  # fmt: skip
    assert messages("yesno") == [FULL_RESET_AGAIN]  # no backup yet: no backup question, one is made
    assert os.path.isdir(os.path.join(fakes.home, "addons", "plugin.video.umbrella"))
    assert not fakes.force_closed and fakes.progress == [] and not os.path.isdir(paths().backups)
    assert LOCK not in fakes.window_props


def test_full_reset_stops_at_the_first_no(fakes, preset_env):
    fakes.yesno_answers([False])
    route([BASE, "-1", "?action=full_reset"])
    assert len(infos()) == 1 and messages("yesno") == [] and not fakes.force_closed
    assert os.path.isdir(os.path.join(fakes.home, "addons", "plugin.video.umbrella"))


def test_the_full_reset_preview_runs_behind_kodis_busy_dialog(fakes, preset_env, monkeypatch):
    """Reading the installed addons can take a while on a slow box: Kodi's busy dialog shows meanwhile, and it is
    closed before the question opens."""
    on, off = "ActivateWindow(busydialognocancel)", "Dialog.Close(busydialognocancel)"
    seen = {}
    for owner, name in ((router, "installed_addons"), (router, "full_preview"), (ui, "show_info")):
        def wrapped(*args, _real=getattr(owner, name), _name=name, **kwargs):
            seen.setdefault(_name, [b for b in STATE.builtins if "busydialognocancel" in b])
            return _real(*args, **kwargs)

        monkeypatch.setattr(owner, name, wrapped)
    fakes.yesno_answers([False])
    route([BASE, "-1", "?action=full_reset"])
    assert seen == {"installed_addons": [on], "full_preview": [on], "show_info": [on, off]}
    assert [b for b in STATE.builtins if "busydialognocancel" in b] == [on, off]


def test_full_reset_closed_with_back_changes_nothing(fakes, preset_env, monkeypatch):
    monkeypatch.setattr(router, "full_reset", lambda *args, **kwargs: pytest.fail("reset ran"))
    fakes.window_clicks = [("action", 92)]
    route([BASE, "-1", "?action=full_reset"])
    assert len(infos()) == 1 and messages("yesno") == [] and LOCK not in fakes.window_props


def test_full_reset_on_a_device_without_system_addons_names_none(fakes, preset_env):
    for folder in ("inputstream.adaptive", "broken.addon"):
        shutil.rmtree(os.path.join(fakes.home, "addons", folder))
    fakes.yesno_answers([False])
    route([BASE, "-1", "?action=full_reset"])
    (question,) = infos()
    assert (question["right_title"], question["right"]) == ("Stays (2)", [STAYS_WIZARD, STAYS_DEVICE])
    assert question["left_title"] == "Removed (11)"


def test_full_reset_after_two_yeses_backs_up_wipes_and_closes(fakes, preset_env):
    fakes.yesno_answers([True, True])
    route([BASE, "-1", "?action=full_reset"])
    assert fakes.force_closed and sorted(os.listdir(os.path.join(fakes.home, "addons"))) == [
        "broken.addon", "inputstream.adaptive", "plugin.program.vagval", "repository.vagval", "script.module.certifi"]
    assert [n for n in os.listdir(paths().backups) if n.startswith("full-") and n.endswith(".zip")]
    assert messages() == []  # Kodi closes at once, with no dialog
    assert LOCK not in fakes.window_props


def test_a_failed_full_reset_says_why_and_kodi_stays_open(fakes, monkeypatch):
    seen = []

    def full_reset(install_env, backup=True):
        seen.append(STATE.window_props.get(LOCK))
        return InstallOutcome(False, "no_space", "900 MB needed")

    monkeypatch.setattr(router, "full_reset", full_reset)
    fakes.yesno_answers([True, True])
    route([BASE, "-1", "?action=full_reset"])
    assert seen == ["install"]  # the reset runs holding the busy lock
    assert messages() == ["There isn't enough free space for the backup." + CR + "900 MB needed"]
    assert not fakes.force_closed and LOCK not in fakes.window_props


def old_backups(*names):
    for name in names:
        put(os.path.join(paths().backups, name), b"PK old backup")


def full_zips():
    return sorted(n for n in os.listdir(paths().backups) if n.startswith("full-") and n.endswith(".zip"))


def test_full_reset_with_a_backup_asks_whether_to_make_a_new_one(fakes, preset_env):
    old_backups("auto-20261020-100000.zip", "manual-20261021-093000.zip")
    fakes.yesno_answers([True, True, False])  # confirm, make a backup, but not sure
    route([BASE, "-1", "?action=full_reset"])
    asked = [d for d in dialogs("yesno")]
    assert len(infos()) == 1 and len(asked) == 2
    assert asked[0]["message"] == BACKUP_Q.format(count=2, date="2026-10-21 09:30")
    assert (asked[0]["yeslabel"], asked[0]["nolabel"]) == ("Make a backup", "No backup")
    assert asked[1]["message"] == FULL_RESET_AGAIN
    assert not fakes.force_closed and full_zips() == []


def test_full_reset_with_no_backup_chosen_makes_no_zip_and_still_wipes_and_closes(fakes, preset_env):
    old_backups("manual-20261021-093000.zip")
    fakes.yesno_answers([True, False, True])  # confirm, No backup, sure
    route([BASE, "-1", "?action=full_reset"])
    asked = messages("yesno")
    assert asked == [BACKUP_Q.format(count=1, date="2026-10-21 09:30"), FULL_RESET_NO_BACKUP] and len(infos()) == 1
    assert fakes.force_closed and full_zips() == [] and os.listdir(paths().backups) == ["manual-20261021-093000.zip"]
    assert sorted(os.listdir(os.path.join(fakes.home, "addons"))) == [
        "broken.addon", "inputstream.adaptive", "plugin.program.vagval", "repository.vagval", "script.module.certifi"]
    assert not os.path.exists(paths().applying)


def test_full_reset_with_make_a_backup_chosen_makes_a_full_zip(fakes, preset_env):
    old_backups("manual-20261021-093000.zip")
    fakes.yesno_answers([True, True, True])
    route([BASE, "-1", "?action=full_reset"])
    assert fakes.force_closed and len(full_zips()) == 1 and messages("yesno")[1] == FULL_RESET_AGAIN


def test_full_reset_passes_the_backup_choice_to_the_core(fakes, preset_env, monkeypatch):
    seen = []
    monkeypatch.setattr(router, "full_reset", lambda install_env, backup=True: seen.append(backup) or InstallOutcome(
        False, "no_space"))
    fakes.yesno_answers([True, True])  # no backup exists: no backup question, one is made
    route([BASE, "-1", "?action=full_reset"])
    old_backups("manual-20261021-093000.zip")
    for answers in ([True, True, True], [True, False, True]):
        fakes.yesno_answers(answers)
        route([BASE, "-1", "?action=full_reset"])
    assert seen == [True, True, False]


def test_declining_at_the_backup_question_or_the_last_one_changes_nothing(fakes, preset_env, monkeypatch):
    monkeypatch.setattr(router, "full_reset", lambda *args, **kwargs: pytest.fail("reset ran"))
    old_backups("manual-20261021-093000.zip")
    fakes.yesno_answers([True, False, False])  # No backup, then not sure
    route([BASE, "-1", "?action=full_reset"])
    fakes.yesno_answers([False])  # the first question
    route([BASE, "-1", "?action=full_reset"])
    assert not fakes.force_closed and full_zips() == [] and LOCK not in fakes.window_props
    assert os.path.isdir(os.path.join(fakes.home, "addons", "plugin.video.umbrella"))


def test_the_full_resets_backup_outlives_a_smart_reset_is_listed_and_restores(fakes, preset_env):
    """I3: FULL reset, then a smart reset: the FULL reset's backup stays, Backup / Restore lists it, and it restores
    with the logins kept beside it."""
    write_json(LocalFS(), paths().pending_logins, LOGINS)
    fakes.yesno_answers([True, True])
    route([BASE, "-1", "?action=full_reset"])
    full = [n for n in os.listdir(paths().backups) if n.startswith("full-") and n.endswith(".zip")]
    assert len(full) == 1 and fakes.force_closed
    fakes.force_closed = False
    fakes.multiselect_answer = [8]  # Subtitles only: nothing to install, so no repository is needed
    fakes.select_answers = [1]
    fakes.yesno_answers([True])
    route([BASE, "-1", "?action=preset&id=confluence-gr"])
    assert fakes.force_closed and [n for n in os.listdir(paths().backups) if n.startswith("auto-")]
    assert os.path.exists(os.path.join(paths().backups, full[0]))
    route([BASE, "1", "?action=backups"])
    row = next(item for item in fakes.listing if item["label"].startswith("full \u00b7 "))
    fakes.force_closed = False
    fakes.select_answers = [0]  # Restore
    fakes.yesno_answers([True])
    route([BASE, "-1", "?" + row["url"].split("?", 1)[1]])
    assert fakes.force_closed and os.path.isdir(os.path.join(fakes.home, "addons", "plugin.video.umbrella"))
    assert read_json(LocalFS(), paths().pending_logins) == LOGINS


@pytest.mark.parametrize("holder, message", [("install", BUSY), ("firstrun", SETUP_RUNNING)])
def test_full_reset_waits_for_the_wizard(fakes, monkeypatch, holder, message):
    monkeypatch.setattr(router, "full_reset", lambda *args, **kwargs: pytest.fail("ran while the wizard was busy"))
    fakes.window_props[LOCK] = holder
    route([BASE, "-1", "?action=full_reset"])
    assert messages() == [message] and infos() == [] and fakes.window_props[LOCK] == holder


# ---- the DNS check ---------------------------------------------------------------------------------


def test_dns_check_ok(fakes):
    serve_bash_ws(fakes, "Cloudflare, Inc.")
    route([BASE, "-1", "?action=dns"])
    assert fakes.dialogs[-1]["message"] == "OK: your DNS is Cloudflare."
    assert messages("yesno") == [] and dialogs("textviewer") == []  # nothing to fix, nothing to ask


def test_dns_check_shows_its_progress_and_looks_up_ten_names(fakes, lookups):
    serve_bash_ws(fakes, "Cloudflare, Inc.")
    route([BASE, "-1", "?action=dns"])
    assert fakes.progress[0] == ("create", ("VAGVAL Wizard", "Checking your DNS with bash.ws\u2026"))
    assert fakes.progress[-1] == ("close", ())
    assert lookups == ["%d.8d14529a476d4e17.bash.ws" % n for n in range(1, 11)]


def test_dns_check_provider_shows_platform_help(fakes, fake_conditions):
    fake_conditions({"System.Platform.OSX"})
    fakes.yesno_answer = False
    serve_bash_ws(fakes, "Cosmote")
    route([BASE, "-1", "?action=dns"])
    tv = textviewer()
    assert tv.startswith("You use your provider's DNS (Cosmote). Switch to Cloudflare 1.1.1.1 or another public DNS. "
                         "How to on macOS:")  # fmt: skip
    assert "System Settings > Network" in tv and "Or once for the whole home, on your router:" in tv
    help_for_macos = help_text(bundled_help(), "osx", "en")
    assert tv == DNS_PROVIDER.format(names="Cosmote", platform="macOS") + "\n\n" + help_for_macos
    assert messages("yesno") == ["Check again?"]


def test_dns_check_names_a_public_resolver_beside_the_providers(fakes, fake_conditions):
    fake_conditions({"System.Platform.Windows"})
    fakes.yesno_answer = False
    serve_bash_ws(fakes, "Cloudflare, Inc.", "Vodafone-panafon Hellenic Telecommunications Company SA")
    route([BASE, "-1", "?action=dns"])
    assert textviewer().startswith(DNS_PROVIDER.format(
        names="Vodafone-panafon Hellenic Telecommunications Company SA", platform="Windows"))  # fmt: skip


def test_dns_help_in_greek(fakes, fake_conditions):
    fake_conditions({"System.Platform.OSX"})
    fakes.language = "el"
    fakes.yesno_answer = False
    serve_bash_ws(fakes, "Cosmote")
    route([BASE, "-1", "?action=dns"])
    assert "Ρυθμίσεις συστήματος > Δίκτυο" in textviewer()


def test_dns_check_again_runs_the_probe_again(fakes):
    fakes.yesno_answers([True, False])
    serve_bash_ws(fakes, "Cosmote")
    route([BASE, "-1", "?action=dns"])
    assert fakes.opener.requests.count(BASH_ID) == 2 and len(dialogs("textviewer")) == 2
    assert messages("yesno") == ["Check again?", "Check again?"]


def test_dns_check_again_stops_once_the_dns_is_fixed(fakes, monkeypatch):
    serve_bash_ws(fakes, "Cosmote")

    def lookup(name):
        if fakes.opener.requests.count(BASH_ID) == 2:  # the second check: the user has switched to Cloudflare
            fakes.opener.serve(BASH_JSON, rows("Cloudflare, Inc."))

    monkeypatch.setattr(env, "lookup_host", lookup)
    fakes.yesno_answers([True])
    route([BASE, "-1", "?action=dns"])
    assert len(dialogs("textviewer")) == 1 and messages("yesno") == ["Check again?"]
    assert fakes.dialogs[-1]["message"] == "OK: your DNS is Cloudflare."


def test_dns_check_when_bash_ws_is_down_still_shows_help(fakes, fake_conditions):  # Review Focus 5
    fake_conditions({"System.Platform.Windows"})
    fakes.yesno_answer = False
    route([BASE, "-1", "?action=dns"])
    tv = textviewer()
    assert tv.startswith("The DNS check couldn't run (bash.ws didn't answer). How to set Cloudflare 1.1.1.1 on "
                         "Windows:")  # fmt: skip
    assert "DNS server assignment" in tv and "OK:" not in tv
    assert tv == DNS_FAILED.format(platform="Windows") + "\n\n" + help_text(bundled_help(), "windows", "en")
    assert messages() == [] and any("DNS check" in line for line in warnings_logged())


def test_dns_check_with_zero_dns_rows_shows_couldnt_check_and_help(fakes, fake_conditions):  # Review Focus 5
    fake_conditions({"System.Platform.Windows"})
    fakes.yesno_answer = False
    serve_bash_ws(fakes)  # bash.ws answers, but no resolver saw the lookups
    route([BASE, "-1", "?action=dns"])
    tv = textviewer()
    assert tv.startswith(DNS_FAILED.format(platform="Windows")) and "DNS server assignment" in tv
    assert messages() == []  # never "OK"


@pytest.mark.parametrize("id_body, json_body", [
    (b"<html>captive portal</html>", None),  # no test id
    (b"8d14529a476d4e17", b"<html>not json</html>"),  # HTML for the resolvers
    (b"8d14529a476d4e17", b'{"error": "rate limited"}'),  # JSON, but not the list of rows
])  # fmt: skip
def test_dns_check_with_an_unexpected_answer_never_says_ok(fakes, fake_conditions, id_body, json_body):
    fake_conditions({"System.Platform.Android"})
    fakes.yesno_answer = False
    fakes.opener.serve(BASH_ID, id_body)
    if json_body is not None:
        fakes.opener.serve(BASH_JSON, json_body)
    route([BASE, "-1", "?action=dns"])
    assert textviewer().startswith(DNS_FAILED.format(platform="Android")) and messages() == []


def test_dns_help_on_libreelec(fakes, fake_conditions, monkeypatch):
    fake_conditions({"System.Platform.Linux"})
    monkeypatch.setattr(env, "read_os_release", lambda: 'NAME="LibreELEC"\nID=libreelec\nVERSION_ID="12.0"\n')
    fakes.yesno_answer = False
    route([BASE, "-1", "?action=dns"])
    tv = textviewer()
    assert tv.startswith(DNS_FAILED.format(platform="LibreELEC"))
    assert "Kodi > Settings > LibreELEC > Connections" in tv


@pytest.mark.parametrize("conditions, os_release, name", [
    ({"System.Platform.TVOS", "System.Platform.OSX"}, "", "Apple TV"),
    ({"System.Platform.IOS", "System.Platform.OSX"}, "", "iPhone / iPad"),
    ({"System.Platform.Linux"}, "ID=coreelec\n", "CoreELEC"),
    ({"System.Platform.Linux"}, "ID=ubuntu\n", "Linux"),
    ({"System.Platform.Android", "System.Platform.Linux"}, "", "Android"),
])  # fmt: skip
def test_dns_help_names_the_platform(fakes, fake_conditions, monkeypatch, conditions, os_release, name):
    fake_conditions(conditions)
    monkeypatch.setattr(env, "read_os_release", lambda: os_release)
    fakes.yesno_answer = False
    route([BASE, "-1", "?action=dns"])
    assert textviewer().startswith(DNS_FAILED.format(platform=name))


def test_dns_help_reads_os_release_only_on_linux(fakes, fake_conditions, monkeypatch):
    fake_conditions({"System.Platform.Windows"})
    monkeypatch.setattr(env, "read_os_release", lambda: pytest.fail("os-release read on Windows"))
    fakes.yesno_answer = False
    route([BASE, "-1", "?action=dns"])
    assert textviewer().startswith(DNS_FAILED.format(platform="Windows"))


def test_dns_check_strips_label_markup_from_owner_names_and_caps_them(fakes, fake_conditions):
    fake_conditions({"System.Platform.Windows"})
    fakes.yesno_answer = False
    serve_bash_ws(fakes, "[COLOR red]Evil[/COLOR] [B]ISP[/B]", "X" * 100, "[CR]Odd]] [name")
    route([BASE, "-1", "?action=dns"])
    first = textviewer().split("\n\n")[0]
    assert first == DNS_PROVIDER.format(names="Evil ISP, " + "X" * 59 + "\u2026, Odd name", platform="Windows")
    assert "[" not in first and "]" not in first


def test_the_dns_help_published_copy_is_used_and_cached(fakes, fake_conditions):
    fake_conditions({"System.Platform.Windows"})
    fakes.yesno_answer = False
    published = {"schema": 1, "updated": "2027-01-01", "platforms": {
        name: {"en": "%s help 2027" % name} for name in
        ("android", "windows", "osx", "ios", "tvos", "linux", "libreelec", "coreelec", "router")}}  # fmt: skip
    fakes.opener.serve(DNS_HELP_URL, json.dumps(published).encode("utf-8"))
    route([BASE, "-1", "?action=dns"])
    assert textviewer() == DNS_FAILED.format(platform="Windows") + "\n\nwindows help 2027\n\nrouter help 2027"
    assert os.path.exists(os.path.join(paths().cache, "dns-help.json"))


def test_a_dns_help_page_that_does_not_parse_falls_back_to_the_bundled_copy(fakes, fake_conditions):
    fake_conditions({"System.Platform.Windows"})
    fakes.yesno_answer = False
    fakes.opener.serve(DNS_HELP_URL, b"<html>captive portal</html>")
    route([BASE, "-1", "?action=dns"])
    assert "DNS server assignment" in textviewer()
    assert not os.path.exists(os.path.join(paths().cache, "dns-help.json"))


def test_load_dns_help_falls_back_to_the_bundled_copy_offline(fakes):
    assert ui.load_dns_help(fakes.opener) == bundled_help()


# ---- the startup service ---------------------------------------------------------------------------


def test_service_runs_phase_b_after_a_smart_reset(fakes, preset_env):
    write_marker(mode="smart", parts=["subtitles"], applied_at=S)
    service_main()
    assert set_ids() == SUBTITLE_SETTINGS
    assert read_record(LocalFS(), paths()).build_id == "confluence-gr"
    assert read_preset_marker(LocalFS(), paths()) is None and not os.path.exists(paths().preset_marker)
    assert fakes.progress_bg and fakes.progress_bg[-1] == ("close", ())  # in a corner of the screen, then closed
    assert fakes.progress == []  # never a dialog in front at Kodi start
    assert [d["heading"] for d in infos()] == [READY] and dialogs("ok") == []
    assert LOCK not in fakes.window_props


def test_service_runs_phase_b_holding_the_firstrun_lock(fakes, preset_env, monkeypatch):
    write_marker()
    seen = []
    real = router.run_preset_setup

    def run_preset_setup(*args):
        seen.append(STATE.window_props.get(LOCK))
        return real(*args)

    monkeypatch.setattr(router, "run_preset_setup", run_preset_setup)
    service_main()
    assert seen == ["firstrun"] and LOCK not in fakes.window_props


def test_service_offers_the_backup_when_the_reset_was_interrupted(fakes, preset_env):
    backup = os.path.join(paths().backups, "auto-20261219-100000.zip")
    put(backup, b"PK backup")
    write_applying(LocalFS(), paths(), Applying("confluence-gr", "1.0.0", backup, S))
    write_marker(mode="smart", applied_at="")  # the removal never finished
    write_json(LocalFS(), preset_logins_path(), LOGINS)
    fakes.yesno_answer = False
    service_main()
    assert messages("yesno")[0].startswith("The install of confluence-gr didn't finish.")
    assert not os.path.exists(paths().preset_marker) and set_ids() == []
    assert read_json(LocalFS(), paths().pending_logins) == LOGINS  # never orphaned
    assert not os.path.exists(preset_logins_path()) and fakes.progress_bg == []
    assert dialogs("ok") == [] and infos() == [] and not fakes.force_closed


def test_service_names_an_interrupted_full_reset_as_such(fakes, preset_env):  # M11
    backup = os.path.join(paths().backups, "full-20261219-100000.zip")
    put(backup, b"PK backup")
    write_applying(LocalFS(), paths(), Applying("full-reset", "20261219-100000", backup, S))
    fakes.yesno_answer = False
    service_main()
    assert messages("yesno")[0].startswith("The FULL reset didn't finish.[CR]Restore the backup made before it?")


def test_service_runs_no_phase_b_after_an_interrupted_reset_it_restored(fakes, preset_env, monkeypatch):
    backup = os.path.join(paths().backups, "auto-20261219-100000.zip")
    put(backup, b"PK backup")
    write_applying(LocalFS(), paths(), Applying("confluence-gr", "1.0.0", backup, S))
    write_marker(mode="smart", applied_at="")
    restored = []
    monkeypatch.setattr(router, "restore_backup", lambda install_env, zip_path: restored.append(zip_path) or
                        InstallOutcome(True, backup=zip_path))  # fmt: skip
    monkeypatch.setattr(router, "run_preset_setup", lambda *args: pytest.fail("Phase B after an interrupted reset"))
    fakes.yesno_answer = True
    service_main()
    assert restored == [backup] and fakes.force_closed


def test_service_update_notice_names_the_new_preset_version(fakes, preset_env):
    write_rec("1.0.0")
    fakes.opener.serve(PRESETS_URL, json.dumps({"schema": 1, "presets": [preset_dict(version="1.0.1")]}).encode())
    service_main()
    assert messages("notification") == [UPDATE_NOTICE]
    assert isinstance(read_json(LocalFS(), paths().settings_state)["last_update_check"], str)


def test_service_update_check_runs_once_a_day(fakes, preset_env):
    write_rec("1.0.0")
    fakes.opener.serve(PRESETS_URL, json.dumps({"schema": 1, "presets": [preset_dict(version="1.0.1")]}).encode())
    service_main()
    service_main()
    assert messages("notification") == [UPDATE_NOTICE] and fakes.opener.requests.count(PRESETS_URL) == 1


def test_service_no_update_notice_when_the_preset_is_current(fakes, preset_env):
    write_rec("1.0.0")
    service_main()
    assert messages("notification") == [] and fakes.opener.requests == [PRESETS_URL]


def test_service_update_check_runs_after_first_start_failed(fakes, preset_env, monkeypatch):  # preflight 15
    write_rec("1.0.0")
    fakes.opener.serve(PRESETS_URL, json.dumps({"schema": 1, "presets": [preset_dict(version="1.0.1")]}).encode())

    def broken(*args, **kwargs):
        raise OSError("cannot read pending.json")

    monkeypatch.setattr(router, "run_first_start", broken)
    service_main()
    assert messages() == [GENERIC] and messages("notification") == [UPDATE_NOTICE]
    assert LOCK not in fakes.window_props


def test_a_failing_update_check_is_only_logged(fakes, preset_env, monkeypatch):
    def broken(*args):
        raise RuntimeError("bug in the update check")

    monkeypatch.setattr(router, "find_update", broken)
    write_marker()
    service_main()
    assert set_ids() == SUBTITLE_SETTINGS  # Phase B ran first
    assert [d["heading"] for d in infos()] == [READY] and dialogs("ok") == []  # and no error
    assert messages("notification") == []
    assert any("update check" in line and "Traceback" in line for line in STATE.logs)


def test_service_phase_b_retry_runs_holding_the_lock_phase_b_held(fakes, preset_env, monkeypatch):  # preflight 29
    calls = record_retries(monkeypatch)
    fakes.kodi_setting_refused = {"subtitles.fontsize"}
    write_marker()
    fakes.yesno_answer = True
    service_main()
    assert infos()[-1]["buttons"] == ["Retry what failed", "Close"] and infos()[-1]["right"] == ["Kodi settings (1)"]
    assert calls == [("confluence-gr", "firstrun")] and LOCK not in fakes.window_props


def test_service_phase_b_retry_declined_runs_nothing_more(fakes, preset_env, monkeypatch):
    calls = record_retries(monkeypatch)
    fakes.kodi_setting_refused = {"subtitles.fontsize"}
    write_marker()
    fakes.yesno_answer = False
    service_main()
    assert calls == [] and read_record(LocalFS(), paths()).failed_parts == ["subtitles"]


def test_service_shows_nothing_when_kodi_shuts_down_during_phase_b(fakes, preset_env):  # preflight 21
    write_rec("1.0.0")
    fakes.opener.serve(PRESETS_URL, json.dumps({"schema": 1, "presets": [preset_dict(version="1.0.1")]}).encode())
    write_marker()
    fakes.abort_requested = True
    service_main()
    assert fakes.dialogs == []  # no result, no error and no update notice while Kodi closes
    assert read_preset_marker(LocalFS(), paths()) is not None  # Phase B goes on at the next start


def test_service_starts_no_phase_b_while_kodi_shuts_down(fakes, preset_env, monkeypatch):  # F1
    write_marker(attempts=1)
    monkeypatch.setattr(router, "run_preset_setup", lambda *args: pytest.fail("Phase B while Kodi shuts down"))
    fakes.abort_requested = True
    service_main()
    assert read_preset_marker(LocalFS(), paths()).attempts == 1 and fakes.dialogs == [] and fakes.progress_bg == []


def test_service_starts_no_phase_b_after_a_first_start_kodi_cut_short(fakes, preset_env, monkeypatch):  # F1
    write_marker()
    monkeypatch.setattr(router, "run_first_start", lambda *args, **kwargs: FirstRunResult("aborted", []))
    monkeypatch.setattr(router, "run_preset_setup", lambda *args: pytest.fail("Phase B after an aborted first start"))
    service_main()
    assert read_preset_marker(LocalFS(), paths()).attempts == 0 and fakes.progress_bg == []


def test_service_offline_leaves_phase_b_to_the_next_start_with_no_attempt_used(fakes, preset_env, monkeypatch):
    """I2: the keepmap fetch says the network is down: Phase B waits for the next start, counts no attempt, and a
    notification says so."""
    fakes.opener.fail(KEEPMAP_URL)
    write_marker(attempts=1)
    monkeypatch.setattr(router, "run_preset_setup", lambda *args: pytest.fail("Phase B while offline"))
    service_main()
    assert messages("notification") == [SETUP_WAITS_OFFLINE] and dialogs("ok") == [] and infos() == []
    assert read_preset_marker(LocalFS(), paths()).attempts == 1 and fakes.progress_bg == []
    assert LOCK not in fakes.window_props


def test_service_runs_the_waiting_phase_b_once_back_online(fakes, preset_env):
    fakes.opener.fail(KEEPMAP_URL)
    write_marker()
    service_main()
    assert set_ids() == [] and read_preset_marker(LocalFS(), paths()).attempts == 0
    with open(ui.BUNDLED_KEEPMAP, "rb") as fh:
        fakes.opener.serve(KEEPMAP_URL, fh.read())
    service_main()
    assert set_ids() == SUBTITLE_SETTINGS and read_preset_marker(LocalFS(), paths()) is None


def test_service_runs_phase_b_when_the_keepmap_fetch_fails_for_another_reason(fakes, preset_env):
    fakes.opener.serve(KEEPMAP_URL, b"<html>captive portal</html>")  # not offline: the bundled keepmap will do
    write_marker()
    service_main()
    assert set_ids() == SUBTITLE_SETTINGS and messages("notification") == []


def test_service_removes_a_damaged_preset_marker_and_keeps_its_logins(fakes, monkeypatch):  # T9 ruling (b)
    put(paths().preset_marker, b"{not json")
    write_json(LocalFS(), preset_logins_path(), LOGINS)
    monkeypatch.setattr(router, "run_preset_setup", lambda *args: pytest.fail("Phase B from a damaged marker"))
    service_main()
    assert not os.path.exists(paths().preset_marker) and not os.path.exists(preset_logins_path())
    assert read_json(LocalFS(), paths().pending_logins) == LOGINS  # handed to the login retry
    assert any("preset_pending.json" in line and "damaged" in line for line in warnings_logged())
    assert fakes.dialogs == []


def test_service_with_nothing_to_do_runs_no_phase_b(fakes, monkeypatch):
    monkeypatch.setattr(router, "run_preset_setup", lambda *args: pytest.fail("Phase B without a marker"))
    service_main()
    assert fakes.dialogs == [] and fakes.progress_bg == [] and fakes.opener.requests == []


def test_service_fetches_the_keepmap_for_a_waiting_preset(fakes, preset_env):
    write_marker()
    service_main()
    assert KEEPMAP_URL in fakes.opener.requests


# ---- Finish setup ----------------------------------------------------------------------------------


def test_finish_setup_runs_a_waiting_preset_marker(fakes, preset_env):
    write_marker(mode="on_top", parts=["subtitles"], applied_at="")
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert set_ids() == SUBTITLE_SETTINGS and not os.path.exists(paths().preset_marker)
    assert [d["heading"] for d in infos()] == [READY]
    assert fakes.progress and fakes.progress_bg == []  # Phase B in front: the wizard is open
    assert messages("notification") == []  # Phase B shows its own progress
    assert "Container.Refresh" in fakes.builtins and LOCK not in fakes.window_props


def test_finish_setup_runs_phase_b_under_the_firstrun_lock(fakes, preset_env, monkeypatch):  # preflight 29
    write_marker(mode="on_top")
    seen = []
    real = router.run_preset_setup

    def run_preset_setup(*args):
        seen.append(STATE.window_props.get(LOCK))
        return real(*args)

    monkeypatch.setattr(router, "run_preset_setup", run_preset_setup)
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert seen == ["firstrun"] and LOCK not in fakes.window_props


def test_finish_setup_offline_with_installs_left_is_refused_and_the_marker_stays(fakes, preset_env, monkeypatch):
    monkeypatch.setattr(router, "run_preset_setup", lambda *args: pytest.fail("Phase B while offline"))
    fakes.opener.fail(KEEPMAP_URL)
    write_marker(mode="on_top", parts=["addon:plugin.video.umbrella", "subtitles"], attempts=1)
    before = open(paths().preset_marker, "rb").read()
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert messages() == ["You're offline, so addons can't be installed now."] and fakes.progress == []
    assert open(paths().preset_marker, "rb").read() == before and LOCK not in fakes.window_props


def test_finish_setup_offline_with_only_settings_left_runs(fakes, preset_env):
    fakes.opener.fail(KEEPMAP_URL)
    write_marker(mode="on_top", parts=["subtitles"])
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert set_ids() == SUBTITLE_SETTINGS and not os.path.exists(paths().preset_marker)


def test_finish_setup_retry_answer_runs_the_retry_under_the_same_lock(fakes, preset_env, monkeypatch):
    calls = record_retries(monkeypatch)
    fakes.kodi_setting_refused = {"subtitles.fontsize"}
    write_marker(mode="on_top")
    fakes.yesno_answer = True
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert calls == [("confluence-gr", "firstrun")]


def test_finish_setup_waits_for_an_install(fakes, preset_env, monkeypatch):
    monkeypatch.setattr(router, "run_preset_setup", lambda *args: pytest.fail("ran while the wizard was busy"))
    write_marker(mode="on_top")
    fakes.window_props[LOCK] = "install"
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert messages() == [BUSY] and fakes.window_props[LOCK] == "install"


def test_finish_setup_shows_nothing_when_kodi_shuts_down(fakes, preset_env):  # preflight 21
    write_marker(mode="on_top")
    fakes.abort_requested = True
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert [d for d in fakes.dialogs if d["kind"] != "notification"] == [] and messages("notification") == []
    assert read_preset_marker(LocalFS(), paths()) is not None


def test_finish_setup_refuses_a_preset_over_an_unfinished_reset(fakes, preset_env, monkeypatch):
    monkeypatch.setattr(router, "run_preset_setup", lambda *args: pytest.fail("Phase B over a half-reset home"))
    write_applying(LocalFS(), paths(), Applying("confluence-gr", "1.0.0", "", S))
    write_marker(mode="smart", applied_at="")
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert messages() == [UNFINISHED] and set_ids() == []
    assert read_preset_marker(LocalFS(), paths()) is not None  # first start offers the backup at the next start


@pytest.mark.parametrize("complete", [True, False])
def test_finish_setup_has_nothing_to_finish_for_a_presets_record_alone(fakes, preset_env, monkeypatch, complete):  # M5
    """A preset's install record (it has parts) with no marker waiting is no build of v2's to set up again."""
    write_record(LocalFS(), paths(), InstallRecord(
        build_id="confluence-gr", name="Confluence GR", version="1.0.0", kodi_min="21.0.0", kodi_max="21.89.99",
        addons=["service.subtitles.greeksubs"], installed_at=S, complete=complete, parts=["subtitles"],
    ))  # fmt: skip
    monkeypatch.setattr(router, "retry_setup", lambda *args: pytest.fail("v2's build setup for a preset"))
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert messages() == [NOTHING_TO_FINISH] and messages("notification") == []
    route([BASE, "1", ""])
    assert "Finish setup" not in fakes.items


def test_finish_setup_still_retries_the_binary_addons_a_restored_presets_record_lists(fakes, preset_env, monkeypatch):
    write_record(LocalFS(), paths(), InstallRecord(
        build_id="confluence-gr", name="Confluence GR", version="1.0.0", kodi_min="21.0.0", kodi_max="21.89.99",
        addons=[], installed_at=S, complete=True, parts=["subtitles"], failed_binaries=["inputstream.adaptive"],
    ))  # fmt: skip
    ran = []
    monkeypatch.setattr(router, "retry_setup", lambda *args: ran.append("retry_setup"))
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert ran == ["retry_setup"]


def test_finish_setup_removes_a_damaged_preset_marker(fakes, monkeypatch):  # T9 ruling (b)
    put(paths().preset_marker, b"{not json")
    write_json(LocalFS(), preset_logins_path(), LOGINS)
    monkeypatch.setattr(router, "run_preset_setup", lambda *args: pytest.fail("Phase B from a damaged marker"))
    route([BASE, "-1", "?action=maint&op=finish_setup"])
    assert messages() == [NOTHING_TO_FINISH]
    assert not os.path.exists(paths().preset_marker) and read_json(LocalFS(), paths().pending_logins) == LOGINS
    assert any("preset_pending.json" in line and "damaged" in line for line in warnings_logged())


def test_home_offers_no_finish_setup_for_a_damaged_preset_marker(fakes):  # T9 ruling (a)
    put(paths().preset_marker, b"{not json")
    route([BASE, "1", ""])
    assert "Finish setup" not in fakes.items
    write_marker(mode="on_top")
    del fakes.plugin_calls[:]
    route([BASE, "1", ""])
    assert fakes.items[0] == "Finish setup"
