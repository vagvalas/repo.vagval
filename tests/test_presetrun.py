"""The PresetOps contract: setting coercion and the repository check (vagval/core/presetrun.py)."""

import pytest
from helpers import FakePresetOps

from vagval.core.presetrun import coerce_setting_value, ensure_repository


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
