import json
import os

import pytest

from vagval.core.catalog import (
    BuildEntry,
    CatalogError,
    builds_for_kodi,
    find_update,
    majors_with_builds,
    parse_catalog,
    release_url,
    upsert_entry,
)
from vagval.core.versions import kodi_range_for_major

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def entry(**kw):
    """A valid catalog entry dict. Kodi is given as kodi="20"/"21" or kodi_min/kodi_max."""
    major = int(kw.pop("kodi", 21))
    kmin, kmax = kodi_range_for_major(major)
    kmin = kw.pop("kodi_min", kmin)
    kmax = kw.pop("kodi_max", kmax)
    data = {
        "id": "main",
        "builder": "vagval",
        "name": "Main",
        "version": "2.0.0",
        "kodi": {"min": kmin, "max": kmax},
        "url": "https://example.invalid/main-2.0.0.zip",
        "size": 1234,
        "sha256": "a" * 64,
        "skin": "skin.estuary",
    }
    data.update(kw)
    return data


def dumps(entries):
    return json.dumps({"schema": 1, "builds": entries}).encode()


def parse(*entries):
    return parse_catalog(dumps(list(entries)))[0]


def mk(**kw):
    return parse(entry(**kw))[0]


def test_parse_valid_and_skips_bad():
    data = json.dumps({"schema": 1, "builds": [entry(id="main", version="2.0.0"), {"id": "broken"}]}).encode()
    entries, errors = parse_catalog(data)
    assert [e.id for e in entries] == ["main"] and len(errors) == 1 and "broken" in errors[0]


def test_parse_maps_fields_and_optional_defaults():
    e = mk()
    assert isinstance(e, BuildEntry)
    assert (e.id, e.builder, e.name, e.version) == ("main", "vagval", "Main", "2.0.0")
    assert (e.kodi_min, e.kodi_max) == ("21.0.0", "21.89.99")
    assert (e.size, e.sha256, e.skin) == (1234, "a" * 64, "skin.estuary")
    assert (e.description, e.preview, e.changelog, e.min_free_mb) == ("", "", "", None)
    full = mk(description="d", preview="p", changelog="c", min_free_mb=500)
    assert (full.description, full.preview, full.changelog, full.min_free_mb) == ("d", "p", "c", 500)


def test_wrong_schema_raises():
    with pytest.raises(CatalogError):
        parse_catalog(b'{"schema": 2, "builds": []}')


def test_not_json_raises():
    with pytest.raises(CatalogError):
        parse_catalog(b"<html>")


def test_duplicate_id_version_is_error():
    entries, errors = parse_catalog(dumps([entry(), entry()]))
    assert len(entries) == 1 and len(errors) == 1


@pytest.mark.parametrize("override", [
    {"sha256": "A" * 64},
    {"sha256": "a" * 63},
    {"sha256": "g" * 64},
    {"size": 0},
    {"size": -5},
    {"size": "1234"},
    {"size": True},
    {"skin": ""},
    {"min_free_mb": "lots"},
])
def test_invalid_field_is_error_naming_the_id(override):
    entries, errors = parse_catalog(dumps([entry(id="bad", **override)]))
    assert entries == [] and len(errors) == 1 and "bad" in errors[0]


def test_missing_kodi_max_is_error_naming_the_id():
    bad = entry(id="bad")
    del bad["kodi"]["max"]
    entries, errors = parse_catalog(dumps([bad]))
    assert entries == [] and len(errors) == 1 and "bad" in errors[0]


def test_filter_by_kodi():
    e20, e21 = entry(id="a", kodi_min="20.0.0", kodi_max="20.89.99"), entry(id="b", kodi_min="21.0.0", kodi_max="21.89.99")
    assert [e.id for e in builds_for_kodi(parse(e20, e21), "21.3.0")] == ["b"]
    assert majors_with_builds(parse(e20, e21)) == [20, 21]


def test_majors_with_builds_is_sorted_and_unique():
    assert majors_with_builds(parse(entry(id="a", kodi=22), entry(id="b", kodi=20), entry(id="c", kodi=22))) == [20, 22]
    assert majors_with_builds([]) == []


def test_find_update():
    assert find_update(parse(entry(id="m", version="2.1.0")), "m", "2.0.0").version == "2.1.0"
    assert find_update(parse(entry(id="m", version="2.0.0")), "m", "2.0.0") is None


def test_find_update_picks_newest_and_matches_id():
    entries = parse(entry(id="m", version="2.1.0"), entry(id="m", version="2.10.0"), entry(id="other", version="9.0.0"))
    assert find_update(entries, "m", "2.0.0").version == "2.10.0"
    assert find_update(entries, "missing", "1.0.0") is None


def test_release_url():
    assert release_url("main", "2.0.0") == "https://github.com/vagvalas/repo.vagval/releases/download/build-main-2.0.0/main-2.0.0.zip"


def test_upsert_replaces_same_id_version():
    first = upsert_entry(None, mk(id="m", version="1.0.0"))
    second = upsert_entry(first, mk(id="m", version="1.0.0", name="New"))
    assert [e.name for e in parse_catalog(second)[0]] == ["New"]


def test_upsert_sorts_and_formats_output():
    out = upsert_entry(None, mk(id="b", version="1.0.0"))
    out = upsert_entry(out, mk(id="a", version="2.0.0"))
    out = upsert_entry(out, mk(id="a", version="1.0.0"))
    entries, errors = parse_catalog(out)
    assert errors == [] and [(e.id, e.version) for e in entries] == [("a", "1.0.0"), ("a", "2.0.0"), ("b", "1.0.0")]
    text = out.decode("utf-8")
    assert text.endswith("\n") and text.startswith('{\n  "schema": 1,')


def test_upsert_round_trips_optional_fields():
    full = mk(description="d", preview="p", changelog="c", min_free_mb=500)
    assert parse_catalog(upsert_entry(None, full))[0] == [full]


def test_upsert_refuses_catalog_with_invalid_entry():
    existing = dumps([entry(id="good"), {"id": "broken"}])
    with pytest.raises(CatalogError) as excinfo:
        upsert_entry(existing, mk(id="new"))
    assert "broken" in str(excinfo.value)


def test_upsert_refuses_catalog_with_non_list_builds():
    with pytest.raises(CatalogError):
        upsert_entry(b'{"schema": 1, "builds": {}}', mk(id="new"))


def test_upsert_adds_to_valid_catalog():
    existing = dumps([entry(id="a", version="1.0.0")])
    out = upsert_entry(existing, mk(id="b", version="1.0.0"))
    entries, errors = parse_catalog(out)
    assert errors == [] and [(e.id, e.version) for e in entries] == [("a", "1.0.0"), ("b", "1.0.0")]


def test_shipped_catalog_is_valid():
    """The repo's builds/builds.json parses with no errors (it lists real builds once they are published)."""
    with open(os.path.join(ROOT, "builds", "builds.json"), "rb") as f:
        _entries, errors = parse_catalog(f.read())
    assert errors == []
