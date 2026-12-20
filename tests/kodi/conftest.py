"""Fixtures for the tests of vagval/kodi/, which import xbmc, xbmcvfs and friends.

The fake Kodi modules live in tests/fakes. They go first on sys.path here (no test outside tests/kodi imports them,
and nothing under vagval/core may; tests/test_core_isolation.py checks that), and every test starts from a clean
fake state in its own temp folder. Time is virtual, so a test that really sleeps fails.
"""

import json
import os
import sys
import time
from pathlib import Path

import pytest

FAKES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fakes")

if FAKES in sys.path:
    sys.path.remove(FAKES)
sys.path.insert(0, FAKES)

from fakestate import ADDON_DIR, STATE  # noqa: E402  (needs the path above)


@pytest.fixture(autouse=True)
def fakes(tmp_path_factory, monkeypatch):
    """The fake Kodi: records builtins, JSON-RPC payloads and writes; STATE.reset gives each test a clean one."""

    def no_sleep(seconds):
        raise AssertionError("time.sleep(%r): the code must wait through xbmc.Monitor, never really sleep" % (seconds,))

    monkeypatch.setattr(time, "sleep", no_sleep)
    STATE.reset(str(tmp_path_factory.mktemp("fakekodi")))  # not inside the test's own tmp_path
    yield STATE
    STATE.reset(None)


@pytest.fixture
def fake_conditions(fakes):
    """fake_conditions({"System.Platform.Android", ...}) sets which boolean conditions Kodi answers True to."""

    def set_conditions(names):
        fakes.conditions = {name.lower() for name in names}

    return set_conditions


@pytest.fixture
def wizard(monkeypatch):
    """The router's seams: the opener is the fake network (the timeout each opener was asked for is recorded in
    STATE.opener_timeouts), closing Kodi is only recorded, and /etc/os-release reads as missing. Not autouse: the router test files ask for it
    (pytestmark), and test_env.py tests the real make_kodi_opener and force_close."""
    from vagval.kodi import env

    def make_kodi_opener(timeout=None):
        STATE.opener_timeouts.append(timeout)
        return STATE.opener

    monkeypatch.setattr(env, "make_kodi_opener", make_kodi_opener)
    monkeypatch.setattr(env, "force_close", lambda: setattr(STATE, "force_closed", True))
    monkeypatch.setattr(env, "read_os_release", lambda: "")  # never this machine's own: a test sets LibreELEC's


# Every Kodi setting helpers.preset_dict() sets, typed as Kodi types it (a list, an integer, the rest text), with the
# value a fresh Kodi has.
PRESET_KODI_SETTINGS = {
    "locale.language": "resource.language.en_gb",
    "locale.country": "USA (12h)",
    "subtitles.languages": ["English"],
    "subtitles.fontsize": 42,
    "subtitles.colorpick": "FFFFFFFF",
    "subtitles.tv": "",
    "locale.subtitlelanguage": "original",
    "general.addonupdates": "1",
    "lookandfeel.font": "Default",
}


@pytest.fixture
def preset_env(fakes):
    """A Kodi for the preset screens, online: the catalog (one preset, helpers.preset_dict()) is served at PRESETS_URL
    and the bundled keepmap at KEEPMAP_URL, repository.vagval is installed, the skin in use is skin.confluence, Kodi
    has every setting the preset sets (PRESET_KODI_SETTINGS) and the home and temp folders are
    helpers.make_reset_home's."""
    from helpers import make_reset_home, preset_dict
    from vagval import KEEPMAP_URL, PRESETS_URL

    preset = preset_dict()
    fakes.opener.serve(PRESETS_URL, json.dumps({"schema": 1, "presets": [preset]}).encode("utf-8"))
    with open(os.path.join(ADDON_DIR, "resources", "keepmap.json"), "rb") as fh:
        fakes.opener.serve(KEEPMAP_URL, fh.read())
    fakes.installed["repository.vagval"] = True
    fakes.skin = "skin.confluence"
    wanted = {key for part in ("language", "subtitles", "kodi_settings") for key in preset[part]}
    assert wanted == set(PRESET_KODI_SETTINGS)  # keep the two in step
    fakes.kodi_settings.update(PRESET_KODI_SETTINGS)
    make_reset_home(Path(fakes.root))
    return fakes
