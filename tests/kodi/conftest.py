"""Fixtures for the tests of vagval/kodi/, which import xbmc, xbmcvfs and friends.

The fake Kodi modules live in tests/fakes. They go first on sys.path here (no test outside tests/kodi imports them,
and nothing under vagval/core may; tests/test_core_isolation.py checks that), and every test starts from a clean
fake state in its own temp folder. Time is virtual, so a test that really sleeps fails.
"""

import os
import sys
import time

import pytest

FAKES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fakes")

if FAKES in sys.path:
    sys.path.remove(FAKES)
sys.path.insert(0, FAKES)

from fakestate import STATE  # noqa: E402  (needs the path above)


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
