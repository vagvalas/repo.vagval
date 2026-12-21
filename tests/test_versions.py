from vagval.core.versions import (
    compare_versions,
    in_range,
    is_newer,
    kodi_major,
    kodi_range_for_major,
    parse_version,
)


def test_parse():
    assert parse_version("21.90.901") == (21, 90, 901)
    assert parse_version("21.3.0-Omega") == (21, 3, 0)
    assert parse_version("3.0.0~beta7") == (3, 0, 0)
    assert parse_version("1.6") == (1, 6)


def test_parse_non_numeric_parts_become_zero():
    assert parse_version("1.x.3") == (1, 0, 3)
    assert parse_version("2.0.0+build5") == (2, 0, 0)


def test_compare_pads():
    assert compare_versions("1.6", "1.6.0") == 0
    assert is_newer("2.0.10", "2.0.9")


def test_compare_orders():
    assert compare_versions("1.9", "1.10") == -1
    assert compare_versions("2.0.1", "2.0") == 1
    assert not is_newer("2.0.0", "2.0.0")
    assert not is_newer("1.9.9", "2.0.0")


def test_ranges():
    assert kodi_range_for_major(20) == ("20.0.0", "20.89.99")
    assert kodi_range_for_major(21) == ("21.0.0", "21.89.99")
    assert kodi_range_for_major(22) == ("21.90.0", "22.89.99")
    assert in_range("21.3.0", "21.0.0", "21.89.99") and not in_range("21.90.901", "21.0.0", "21.89.99")
    assert in_range("21.90.901", *kodi_range_for_major(22)) and not in_range("20.5.0", "21.0.0", "21.89.99")


def test_in_range_is_inclusive():
    assert in_range("21.0.0", "21.0.0", "21.89.99")
    assert in_range("21.89.99", "21.0.0", "21.89.99")


def test_kodi_major():
    assert kodi_major("21.90.901") == 22
    assert kodi_major("21.3.0") == 21
    assert kodi_major("20.5.0") == 20
