import dataclasses
import itertools
import json
import os
import sqlite3
import zipfile
from contextlib import closing

import pytest
from helpers import write_zip

from vagval.core import validate
from vagval.core.catalog import BuildEntry
from vagval.core.keepmap import load_keepmap
from vagval.core.validate import validate_package

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "addon_xml")

SEREN_SETTINGS = "userdata/addon_data/plugin.video.seren/settings.xml"
FEN_DB = "userdata/addon_data/plugin.video.fenlight/databases/settings.db"


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))


def fx(name):
    return read(os.path.join(FIXTURES, name + ".xml"))


def seren_xml(trakt_auth=None, **others):
    """A Seren settings.xml; keyword names stand for setting ids with "_" read as ".", like trakt_auth."""
    settings = dict(others)
    if trakt_auth is not None:
        settings["trakt.auth"] = trakt_auth
    body = "".join('<setting id="%s">%s</setting>' % (k.replace("_", "."), v) for k, v in settings.items())
    return ('<settings version="2">%s</settings>' % body).encode("utf-8")


def fen_db(tmp_path, rows):
    """Bytes of a Fen Light settings DB; rows maps setting_id -> (value, default)."""
    path = str(tmp_path / "fen-settings.db")
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(
            "CREATE TABLE settings (setting_id text not null unique, setting_type text, "
            "setting_default text, setting_value text)"
        )
        conn.executemany(
            "INSERT INTO settings VALUES (?, 'string', ?, ?)",
            [(sid, default, value) for sid, (value, default) in rows.items()],
        )
        conn.commit()
    return read(path)


def manifest_bytes(**over):
    doc = {
        "schema": 1,
        "kind": "build",
        "id": "main",
        "name": "Main",
        "version": "2.0.0",
        "kodi": {"min": "21.0.0", "max": "21.89.99"},
        "skin": "skin.estuary",
        "binary_addons": [],
        "enable": ["plugin.video.seren", "repository.vagval", "skin.estuary"],
        "origins": {},
        "settings": {"lookandfeel.skin": "skin.estuary"},
        "repositories": ["repository.vagval"],
    }
    doc.update(over)
    return json.dumps(doc).encode("utf-8")


def good_build_members(**manifest_over):
    return {
        "build.json": manifest_bytes(**manifest_over),
        "addons/plugin.video.seren/addon.xml": fx("plugin.video.seren"),
        "addons/plugin.video.seren/seren.py": b"print('seren')\n",
        "addons/repository.vagval/addon.xml": fx("repository.vagval"),
        "addons/skin.estuary/addon.xml": fx("skin.estuary"),
        SEREN_SETTINGS: seren_xml(**{"general_language": "en"}),
        "userdata/favourites.xml": b"<favourites/>",
        "userdata/keymaps/keyboard.xml": b"<keymap/>",
    }


def good_backup_members(**manifest_over):
    members = good_build_members(kind="backup", **manifest_over)
    members.update(
        {
            "userdata/guisettings.xml": b"<settings/>",
            "userdata/profiles.xml": b"<profiles/>",
            "userdata/Database/MyVideos131.db": b"",
            "userdata/peripheral_data/x.xml": b"<x/>",
        }
    )
    return members


def entry(**kw):
    base = BuildEntry(
        id="main", builder="vagval", name="Main", version="2.0.0", kodi_min="21.0.0", kodi_max="21.89.99",
        url="https://example.invalid/main-2.0.0.zip", size=1, sha256="a" * 64, skin="skin.estuary",
    )
    return dataclasses.replace(base, **kw)


@pytest.fixture
def check(tmp_path):
    """check(members, expected=None) -> (manifest, errors) for a zip written from members."""
    counter = itertools.count()

    def run(members, expected=None):
        return validate_package(write_zip(tmp_path / ("p%d.zip" % next(counter)), members), KM, expected)

    return run


@pytest.fixture
def errors_for(check):
    """errors_for(extra=None, remove=(), **manifest_overrides) -> errors for a build made from the good members."""

    def run(extra=None, remove=(), **manifest_over):
        members = good_build_members(**manifest_over)
        members.update(extra or {})
        for name in remove:
            del members[name]
        return check(members)[1]

    return run


def has(errors, *needles):
    return any(all(n in e for n in needles) for e in errors)


# ---- a good package --------------------------------------------------------------------------------


def test_good_build_passes(tmp_path):
    m, errs = validate_package(write_zip(tmp_path / "b.zip", good_build_members()), KM)
    assert errs == [] and m.id == "main"


def test_directory_entries_are_allowed(check):
    members = good_build_members()
    members.update({"userdata/": b"", "addons/": b"", "addons/skin.estuary/": b"", "userdata/addon_data/": b""})
    assert check(members)[1] == []


def test_good_backup_passes(check):
    m, errs = check(good_backup_members())
    assert errs == [] and m.kind == "backup"


def test_build_may_carry_a_settings_db_without_credentials(tmp_path, check):
    members = good_build_members()
    members[FEN_DB] = fen_db(tmp_path, {"rd.token": ("empty_setting", "empty_setting"), "x": ("1", "1")})
    assert check(members)[1] == []


# ---- the zip itself --------------------------------------------------------------------------------


def test_not_a_zip(tmp_path):
    (tmp_path / "x.zip").write_bytes(b"nope")
    manifest, errs = validate_package(str(tmp_path / "x.zip"), KM)
    assert manifest is None and errs


def test_missing_file_is_reported(tmp_path):
    manifest, errs = validate_package(str(tmp_path / "missing.zip"), KM)
    assert manifest is None and errs


def test_truncated_zip_is_reported(tmp_path):
    data = read(write_zip(tmp_path / "ok.zip", good_build_members()))
    (tmp_path / "cut.zip").write_bytes(data[: len(data) // 2])
    manifest, errs = validate_package(str(tmp_path / "cut.zip"), KM)
    assert manifest is None and errs


@pytest.mark.parametrize("name", ["../evil", "a/../../evil", "/abs", "C:/x", "..\\evil"])
def test_unsafe_names(check, name):
    _, errs = check({**good_build_members(), name: b""})
    assert has(errs, "unsafe")


@pytest.mark.parametrize("name", [
    "addons//evil/evil.dll", "addons//evil/addon.xml", "addons//packages/old.zip", "addons/./evil/evil.dll",
    "./addons/evil/evil.dll", "userdata//Database/Addons33.db", "addons/evil//evil.dll",
])
def test_empty_or_dot_segments_are_unsafe_in_a_build(check, name):
    manifest, errs = check({**good_build_members(), name: b"MZ"})
    assert manifest is not None and has(errs, "unsafe", name)


@pytest.mark.parametrize("name", [
    "addons//evil/evil.dll", "addons//evil/addon.xml", "addons//packages/old.zip", "addons/./evil/evil.dll",
    "./addons/evil/evil.dll", "userdata//Thumbnails/0/a.jpg",
])
def test_empty_or_dot_segments_are_unsafe_in_a_backup(check, name):
    manifest, errs = check({**good_backup_members(), name: b"MZ"})
    assert manifest is not None and has(errs, "unsafe", name)


def test_unsafe_directory_entry(check):
    _, errs = check({**good_build_members(), "../evil/": b""})
    assert has(errs, "unsafe")


def test_unsafe_name_is_reported_once(check):
    _, errs = check({**good_build_members(), "../evil": b""})
    assert len([e for e in errs if "../evil" in e]) == 1


def test_duplicate_members_rejected(tmp_path):
    path = str(tmp_path / "dup.zip")
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in good_build_members().items():
            zf.writestr(name, data)
        with pytest.warns(UserWarning):  # zipfile warns about the duplicate name it is told to write
            zf.writestr(SEREN_SETTINGS, seren_xml(trakt_auth="T"))
    _, errs = validate_package(path, KM)
    assert has(errs, "duplicate", SEREN_SETTINGS)


def zip_with_bad_crc(path, members, damage):
    """A stored zip where the one occurrence of the bytes `damage` in the file data has a letter changed."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    raw = read(path)
    assert raw.count(damage) == 1
    with open(path, "wb") as fh:
        fh.write(raw.replace(damage, damage[:-1] + b"X"))
    return path


def test_corrupt_addon_xml_is_reported_not_raised(tmp_path):
    path = zip_with_bad_crc(str(tmp_path / "bad-crc.zip"), good_build_members(), b'<addon id="skin.estuary"')
    manifest, errs = validate_package(path, KM)
    assert manifest is not None and has(errs, "addons/skin.estuary/addon.xml", "cannot be read")


def test_corrupt_login_store_is_reported_not_raised(tmp_path):
    members = good_build_members()
    members[SEREN_SETTINGS] = seren_xml(**{"general_language": "en-quirky"})
    path = zip_with_bad_crc(str(tmp_path / "bad-crc.zip"), members, b"en-quirky")
    manifest, errs = validate_package(path, KM)
    assert manifest is not None and has(errs, SEREN_SETTINGS, "cannot be read")


def test_corrupt_manifest_is_reported_not_raised(tmp_path):
    path = zip_with_bad_crc(str(tmp_path / "bad-crc.zip"), good_build_members(), b'"id": "main"')
    manifest, errs = validate_package(path, KM)
    assert manifest is None and has(errs, "build.json", "cannot be read")


def test_unexpected_failure_is_reported_not_raised(check, monkeypatch):
    def boom(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(validate, "is_binary_addon", boom)
    manifest, errs = check(good_build_members())
    assert manifest is None and len(errs) == 1 and "RuntimeError: boom" in errs[0]


def test_oversized_member_is_not_read(check, monkeypatch):
    monkeypatch.setattr(validate, "MAX_MEMBER_BYTES", 64)
    manifest, errs = check(good_build_members())
    assert manifest is None and has(errs, "build.json", "too large")


# ---- build.json ------------------------------------------------------------------------------------


def test_missing_manifest(check):
    manifest, errs = check({"addons/skin.estuary/addon.xml": fx("skin.estuary")})
    assert manifest is None and has(errs, "build.json")


@pytest.mark.parametrize("data", [b"not json", b"[]", b'{"schema": 1}', b'{"schema": 9, "kind": "build"}'])
def test_invalid_manifest(check, data):
    manifest, errs = check({**good_build_members(), "build.json": data})
    assert manifest is None and has(errs, "build.json")


def test_unsafe_name_and_missing_manifest_both_reported(check):
    manifest, errs = check({"../evil": b""})
    assert manifest is None and has(errs, "unsafe") and has(errs, "build.json")


def test_manifest_is_returned_alongside_errors(check):
    manifest, errs = check({**good_build_members(), "userdata/Thumbnails/0/a.jpg": b""})
    assert manifest is not None and manifest.id == "main" and errs


# ---- build path rules ------------------------------------------------------------------------------


@pytest.mark.parametrize("extra,needle", [
    ({"addons/inputstream.adaptive/addon.xml": fx("inputstream.adaptive"),
      "addons/inputstream.adaptive/inputstream.adaptive.dll": b"MZ"}, "binary"),
    ({"userdata/Database/Addons33.db": b""}, "userdata/Database/"),
    ({"userdata/Thumbnails/0/a.jpg": b""}, "Thumbnails"),
    ({"userdata/guisettings.xml": b"<settings/>"}, "guisettings.xml"),
    ({"userdata/profiles.xml": b"<profiles/>"}, "profiles.xml"),
    ({"userdata/peripheral_data/x.xml": b"<x/>"}, "peripheral_data"),
    ({"addons/packages/old.zip": b"PK"}, "addons/packages/"),
    ({"addons/temp/x": b""}, "addons/temp/"),
    ({"kodi.log": b""}, "kodi.log"),
    ({"RssFeeds.xml": b""}, "RssFeeds.xml"),
    ({"userdata/addon_data/plugin.video.seren/cache.db": b""}, "cache.db"),
    ({"userdata/addon_data/plugin.video.seren/settings.xml": seren_xml(trakt_auth="T")}, "plugin.video.seren:trakt.auth"),
    ({"../evil": b""}, "unsafe"),
])
def test_violations(tmp_path, extra, needle):
    _, errs = validate_package(write_zip(tmp_path / "b.zip", {**good_build_members(), **extra}), KM)
    assert any(needle in e for e in errs)


def test_filled_db_login_is_reported(tmp_path, check):
    members = good_build_members()
    members[FEN_DB] = fen_db(tmp_path, {"rd.token": ("secret", "empty_setting")})
    _, errs = check(members)
    assert has(errs, "plugin.video.fenlight:rd.token")


def test_every_filled_login_is_reported(check):
    members = good_build_members()
    members[SEREN_SETTINGS] = seren_xml(trakt_auth="T", **{"rd_auth": "R"})
    _, errs = check(members)
    assert has(errs, "plugin.video.seren:trakt.auth") and has(errs, "plugin.video.seren:rd.auth")


def test_unparseable_login_store_is_reported_not_raised(check):
    manifest, errs = check({**good_build_members(), SEREN_SETTINGS: b"<settings><setting"})
    assert manifest is not None and has(errs, "cannot check plugin.video.seren for logins")


def test_login_store_with_unknown_xml_encoding_is_reported_not_raised(check):
    bogus = b'<?xml version="1.0" encoding="bogus"?><settings/>'
    manifest, errs = check({**good_build_members(), SEREN_SETTINGS: bogus})
    assert manifest is not None and has(errs, "cannot check plugin.video.seren for logins")


def test_non_sqlite_login_store_is_reported_not_raised(check):
    manifest, errs = check({**good_build_members(), FEN_DB: b"this is not a database" * 50})
    assert manifest is not None and has(errs, "cannot check plugin.video.fenlight for logins")


def test_every_unreadable_store_and_every_login_is_reported_together(tmp_path, check):
    members = good_build_members()
    members[SEREN_SETTINGS] = b"<settings><setting"
    members[FEN_DB] = fen_db(tmp_path, {"rd.token": ("secret", "empty_setting")})
    members["userdata/addon_data/plugin.video.youtube/api_keys.json"] = b"{}"
    _, errs = check(members)
    assert has(errs, "cannot check plugin.video.seren") and has(errs, "plugin.video.fenlight:rd.token")
    assert has(errs, "plugin.video.youtube:api_keys.json")


def test_file_login_store_is_reported(check):
    members = good_build_members()
    members["userdata/addon_data/plugin.video.youtube/access_manager.json"] = b'{"token": "x"}'
    _, errs = check(members)
    assert has(errs, "plugin.video.youtube:access_manager.json")


def test_filled_login_is_found_case_insensitively(check):
    members = good_build_members()
    del members[SEREN_SETTINGS]
    members[SEREN_SETTINGS.replace("userdata", "UserData")] = seren_xml(trakt_auth="T")
    _, errs = check(members)
    assert has(errs, "plugin.video.seren:trakt.auth")


# ---- addons ----------------------------------------------------------------------------------------


def test_binary_addon_by_manifest_alone(check):
    members = good_build_members(enable=["inputstream.adaptive", "plugin.video.seren", "repository.vagval", "skin.estuary"])
    members["addons/inputstream.adaptive/addon.xml"] = fx("inputstream.adaptive")
    _, errs = check(members)
    assert has(errs, "inputstream.adaptive", "binary")


def test_binary_addon_by_file_alone(check):
    members = good_build_members()
    members["addons/plugin.video.seren/lib/native.so.1"] = b"\x7fELF"
    _, errs = check(members)
    assert has(errs, "plugin.video.seren", "binary")


def test_binary_addon_rejected_in_backup_too(check):
    members = good_backup_members()
    members["addons/inputstream.adaptive/addon.xml"] = fx("inputstream.adaptive")
    _, errs = check(members)
    assert has(errs, "inputstream.adaptive", "binary")


@pytest.mark.parametrize("xml", [b"", b"<addon", b"<other id='x'/>", b"<addon version='1'/>",
                                 b'<?xml version="1.0" encoding="bogus"?><addon id="skin.estuary"/>'])
def test_malformed_addon_xml_is_reported_not_raised(check, xml):
    _, errs = check({**good_build_members(), "addons/skin.estuary/addon.xml": xml})
    assert has(errs, "addons/skin.estuary/addon.xml")


def test_addon_without_addon_xml(check):
    members = good_build_members()
    del members["addons/skin.estuary/addon.xml"]
    members["addons/skin.estuary/skin.py"] = b""
    _, errs = check(members)
    assert has(errs, "skin.estuary", "addon.xml")


def test_addon_id_must_match_its_folder(check):
    members = good_build_members()
    members["addons/skin.estuary/addon.xml"] = fx("plugin.video.seren")
    _, errs = check(members)
    assert has(errs, "addons/skin.estuary/addon.xml", "plugin.video.seren")


@pytest.mark.parametrize("root", ["Addons", "ADDONS", "aDDons"])
def test_backup_addon_under_a_case_variant_of_addons_is_checked(check, root):
    members = good_backup_members()
    members[root + "/evil/addon.xml"] = fx("plugin.video.seren").replace(b"plugin.video.seren", b"evil")
    members[root + "/evil/evil.dll"] = b"MZ"
    _, errs = check(members)
    assert has(errs, "evil", "binary")


def test_backup_addon_xml_under_a_case_variant_of_addons_is_checked(check):
    members = good_backup_members()
    members["Addons/skin.estuary/addon.xml"] = b"<addon"
    _, errs = check(members)
    assert has(errs, "skin.estuary/addon.xml", "unusable")


def test_backup_second_addon_xml_under_a_case_variant_is_checked_too(check):
    members = good_backup_members()
    members["Addons/skin.estuary/addon.xml"] = fx("inputstream.adaptive").replace(b"inputstream.adaptive", b"skin.estuary")
    _, errs = check(members)
    assert has(errs, "skin.estuary", "binary")


def test_backup_case_variant_addons_folder_without_addon_xml(check):
    members = good_backup_members()
    members["Addons/evil/evil.dll"] = b"MZ"
    _, errs = check(members)
    assert has(errs, "evil", "no addon.xml")


def test_backup_case_variant_packages_folder_is_not_an_addon(check):
    _, errs = check({**good_backup_members(), "Addons/Packages/old.zip": b"PK"})
    assert has(errs, "Packages") and not has(errs, "no addon.xml")


def test_backup_with_a_clean_case_variant_addon_passes(check):
    members = good_backup_members()
    members["Addons/skin.estuary/addon.xml"] = members.pop("addons/skin.estuary/addon.xml")
    assert check(members)[1] == []


def test_packages_and_temp_folders_are_not_addons(check):
    _, errs = check({**good_build_members(), "addons/packages/old.zip": b"PK", "addons/temp/x": b""})
    assert not has(errs, "no addon.xml") and not has(errs, "enable")


# ---- manifest settings -----------------------------------------------------------------------------


@pytest.mark.parametrize("setting", ["audiooutput.audiodevice", "videoscreen.resolution", "services.webserverpassword",
                                     "network.httpproxyusername", "services.devicename"])
def test_device_setting_in_manifest_rejected(errors_for, setting):
    assert has(errors_for(settings={setting: "x"}), setting)


def test_ordinary_manifest_settings_pass(errors_for):
    assert errors_for(settings={"lookandfeel.skin": "skin.estuary", "locale.country": "Australia (24h)"}) == []


def test_device_setting_in_backup_manifest_rejected(check):
    _, errs = check(good_backup_members(settings={"audiooutput.audiodevice": "x"}))
    assert has(errs, "audiooutput.audiodevice")


# ---- enable vs addon dirs --------------------------------------------------------------------------


def test_enable_must_match_addon_dirs(errors_for):
    errs = errors_for(enable=["plugin.video.ghost", "plugin.video.seren", "repository.vagval", "skin.estuary"])
    assert has(errs, "plugin.video.ghost")


def test_addon_dir_missing_from_enable(errors_for):
    errs = errors_for(enable=["plugin.video.seren", "skin.estuary"])
    assert has(errs, "repository.vagval", "enable")


def test_enable_order_and_repeats_do_not_matter(errors_for):
    assert errors_for(enable=["skin.estuary", "repository.vagval", "plugin.video.seren", "skin.estuary"]) == []


def test_backup_enable_need_not_match_addon_dirs(check):
    assert check(good_backup_members(enable=["plugin.video.ghost"]))[1] == []


# ---- backups ---------------------------------------------------------------------------------------


def validate_backup(check, extra):
    members = good_backup_members()
    members.update(extra)
    return check(members)[1]


def test_backup_allows_library_db(check):
    assert validate_backup(check, {"userdata/Database/MyVideos131.db": b""}) == []


@pytest.mark.parametrize("extra,needle", [
    ({"userdata/Thumbnails/0/a.jpg": b""}, "Thumbnails"),
    ({"userdata/Database/Addons33.db": b""}, "Addons33.db"),
    ({"userdata/Database/Textures13.db": b""}, "Textures13.db"),
    ({"addons/packages/old.zip": b"PK"}, "addons/packages/"),
    ({"kodi.log": b""}, "kodi.log"),
    ({"../evil": b""}, "unsafe"),
])
def test_backup_violations(check, extra, needle):
    assert has(validate_backup(check, extra), needle)


def test_backup_keeps_logins(check):
    assert validate_backup(check, {SEREN_SETTINGS: seren_xml(trakt_auth="T")}) == []


# ---- expected catalog entry ------------------------------------------------------------------------


def test_expected_match(check):
    assert check(good_build_members(), expected=entry())[1] == []


def test_expected_mismatch(tmp_path):
    zip_ok = write_zip(tmp_path / "b.zip", good_build_members())
    _, errs = validate_package(zip_ok, KM, expected=entry(version="9.9.9"))
    assert any("version" in e for e in errs)


@pytest.mark.parametrize("field,value", [("id", "other"), ("version", "9.9.9"), ("kodi_min", "20.0.0"), ("kodi_max", "20.89.99")])
def test_each_expected_field_is_checked(check, field, value):
    _, errs = check(good_build_members(), expected=entry(**{field: value}))
    assert len(errs) == 1 and field.replace("kodi_", "") in errs[0] and value in errs[0]


def test_expected_rejects_a_backup(check):
    _, errs = check(good_backup_members(), expected=entry())
    assert has(errs, "backup")


def test_expected_checked_alongside_other_problems(check):
    _, errs = check({**good_build_members(), "userdata/Thumbnails/0/a.jpg": b""}, expected=entry(version="9.9.9"))
    assert has(errs, "Thumbnails") and has(errs, "version")
