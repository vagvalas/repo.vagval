import itertools
import os
import zipfile

import pytest
from helpers import SEREN_SETTINGS, fen_db, fx, good_backup_members, read, seren_xml, write_zip

from vagval.core import validate
from vagval.core.keepmap import load_keepmap
from vagval.core.validate import validate_package

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FEN_DB = "userdata/addon_data/plugin.video.fenlight/databases/settings.db"

KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))


def rich_backup_members(**manifest_over):
    """A backup that also carries the device files a backup keeps."""
    members = good_backup_members(**manifest_over)
    members.update(
        {
            "userdata/guisettings.xml": b"<settings/>",
            "userdata/profiles.xml": b"<profiles/>",
            "userdata/Database/MyVideos131.db": b"",
            "userdata/peripheral_data/x.xml": b"<x/>",
        }
    )
    return members


@pytest.fixture
def check(tmp_path):
    """check(members) -> (manifest, errors) for a zip written from members."""
    counter = itertools.count()

    def run(members):
        return validate_package(write_zip(tmp_path / ("p%d.zip" % next(counter)), members), KM)

    return run


@pytest.fixture
def errors_for(check):
    """errors_for(extra=None, remove=(), **manifest_overrides) -> errors for a backup made from the good members."""

    def run(extra=None, remove=(), **manifest_over):
        members = good_backup_members(**manifest_over)
        members.update(extra or {})
        for name in remove:
            del members[name]
        return check(members)[1]

    return run


def has(errors, *needles):
    return any(all(n in e for n in needles) for e in errors)


# ---- a good package --------------------------------------------------------------------------------


def test_good_backup_passes(tmp_path):
    m, errs = validate_package(write_zip(tmp_path / "b.zip", good_backup_members()), KM)
    assert errs == [] and m.id == "backup" and m.kind == "backup"


def test_directory_entries_are_allowed(check):
    members = good_backup_members()
    members.update({"userdata/": b"", "addons/": b"", "addons/skin.estuary/": b"", "userdata/addon_data/": b""})
    assert check(members)[1] == []


def test_a_backup_with_the_device_files_passes(check):
    m, errs = check(rich_backup_members())
    assert errs == [] and m.kind == "backup"


def test_backup_may_carry_a_settings_db_with_credentials(tmp_path, check):
    members = good_backup_members()
    members[FEN_DB] = fen_db(tmp_path, {"rd.token": ("secret", "empty_setting"), "x": ("1", "1")})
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
    data = read(write_zip(tmp_path / "ok.zip", good_backup_members()))
    (tmp_path / "cut.zip").write_bytes(data[: len(data) // 2])
    manifest, errs = validate_package(str(tmp_path / "cut.zip"), KM)
    assert manifest is None and errs


@pytest.mark.parametrize("name", ["../evil", "a/../../evil", "/abs", "C:/x", "..\\evil"])
def test_unsafe_names(check, name):
    _, errs = check({**good_backup_members(), name: b""})
    assert has(errs, "unsafe")


@pytest.mark.parametrize("name", [
    "addons//evil/evil.dll", "addons//evil/addon.xml", "addons//packages/old.zip", "addons/./evil/evil.dll",
    "./addons/evil/evil.dll", "userdata//Thumbnails/0/a.jpg",
])
def test_empty_or_dot_segments_are_unsafe(check, name):
    manifest, errs = check({**rich_backup_members(), name: b"MZ"})
    assert manifest is not None and has(errs, "unsafe", name)


def test_unsafe_directory_entry(check):
    _, errs = check({**good_backup_members(), "../evil/": b""})
    assert has(errs, "unsafe")


def test_unsafe_name_is_reported_once(check):
    _, errs = check({**good_backup_members(), "../evil": b""})
    assert len([e for e in errs if "../evil" in e]) == 1


def test_duplicate_members_rejected(tmp_path):
    path = str(tmp_path / "dup.zip")
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in good_backup_members().items():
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
    path = zip_with_bad_crc(str(tmp_path / "bad-crc.zip"), good_backup_members(), b'<addon id="skin.estuary"')
    manifest, errs = validate_package(path, KM)
    assert manifest is not None and has(errs, "addons/skin.estuary/addon.xml", "cannot be read")


def test_corrupt_manifest_is_reported_not_raised(tmp_path):
    path = zip_with_bad_crc(str(tmp_path / "bad-crc.zip"), good_backup_members(), b'"id": "backup"')
    manifest, errs = validate_package(path, KM)
    assert manifest is None and has(errs, "build.json", "cannot be read")


def test_unexpected_failure_is_reported_not_raised(check, monkeypatch):
    def boom(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(validate, "is_binary_addon", boom)
    manifest, errs = check(good_backup_members())
    assert manifest is None and len(errs) == 1 and "RuntimeError: boom" in errs[0]


def test_oversized_member_is_not_read(check, monkeypatch):
    monkeypatch.setattr(validate, "MAX_MEMBER_BYTES", 64)
    manifest, errs = check(good_backup_members())
    assert manifest is None and has(errs, "build.json", "too large")


# ---- build.json ------------------------------------------------------------------------------------


def test_missing_manifest(check):
    manifest, errs = check({"addons/skin.estuary/addon.xml": fx("skin.estuary")})
    assert manifest is None and has(errs, "build.json")


@pytest.mark.parametrize("data", [b"not json", b"[]", b'{"schema": 1}', b'{"schema": 9, "kind": "build"}'])
def test_invalid_manifest(check, data):
    manifest, errs = check({**good_backup_members(), "build.json": data})
    assert manifest is None and has(errs, "build.json")


def test_unsafe_name_and_missing_manifest_both_reported(check):
    manifest, errs = check({"../evil": b""})
    assert manifest is None and has(errs, "unsafe") and has(errs, "build.json")


def test_manifest_is_returned_alongside_errors(check):
    manifest, errs = check({**good_backup_members(), "userdata/Thumbnails/0/a.jpg": b""})
    assert manifest is not None and manifest.id == "backup" and errs


# ---- addons ----------------------------------------------------------------------------------------


def test_binary_addon_by_manifest_alone(check):
    members = good_backup_members(enable=["inputstream.adaptive", "plugin.video.seren", "repository.vagval", "skin.estuary"])
    members["addons/inputstream.adaptive/addon.xml"] = fx("inputstream.adaptive")
    _, errs = check(members)
    assert has(errs, "inputstream.adaptive", "binary")


def test_binary_addon_by_file_alone(check):
    members = good_backup_members()
    members["addons/plugin.video.seren/lib/native.so.1"] = b"\x7fELF"
    _, errs = check(members)
    assert has(errs, "plugin.video.seren", "binary")


def test_binary_addon_rejected_in_backup_too(check):
    members = rich_backup_members()
    members["addons/inputstream.adaptive/addon.xml"] = fx("inputstream.adaptive")
    _, errs = check(members)
    assert has(errs, "inputstream.adaptive", "binary")


@pytest.mark.parametrize("xml", [b"", b"<addon", b"<other id='x'/>", b"<addon version='1'/>",
                                 b'<?xml version="1.0" encoding="bogus"?><addon id="skin.estuary"/>'])
def test_malformed_addon_xml_is_reported_not_raised(check, xml):
    _, errs = check({**good_backup_members(), "addons/skin.estuary/addon.xml": xml})
    assert has(errs, "addons/skin.estuary/addon.xml")


def test_addon_without_addon_xml(check):
    members = good_backup_members()
    del members["addons/skin.estuary/addon.xml"]
    members["addons/skin.estuary/skin.py"] = b""
    _, errs = check(members)
    assert has(errs, "skin.estuary", "addon.xml")


def test_addon_id_must_match_its_folder(check):
    members = good_backup_members()
    members["addons/skin.estuary/addon.xml"] = fx("plugin.video.seren")
    _, errs = check(members)
    assert has(errs, "addons/skin.estuary/addon.xml", "plugin.video.seren")


@pytest.mark.parametrize("root", ["Addons", "ADDONS", "aDDons"])
def test_backup_addon_under_a_case_variant_of_addons_is_checked(check, root):
    members = rich_backup_members()
    members[root + "/evil/addon.xml"] = fx("plugin.video.seren").replace(b"plugin.video.seren", b"evil")
    members[root + "/evil/evil.dll"] = b"MZ"
    _, errs = check(members)
    assert has(errs, "evil", "binary")


def test_backup_addon_xml_under_a_case_variant_of_addons_is_checked(check):
    members = rich_backup_members()
    members["Addons/skin.estuary/addon.xml"] = b"<addon"
    _, errs = check(members)
    assert has(errs, "skin.estuary/addon.xml", "unusable")


def test_backup_second_addon_xml_under_a_case_variant_is_checked_too(check):
    members = rich_backup_members()
    members["Addons/skin.estuary/addon.xml"] = fx("inputstream.adaptive").replace(b"inputstream.adaptive", b"skin.estuary")
    _, errs = check(members)
    assert has(errs, "skin.estuary", "binary")


def test_backup_case_variant_addons_folder_without_addon_xml(check):
    members = rich_backup_members()
    members["Addons/evil/evil.dll"] = b"MZ"
    _, errs = check(members)
    assert has(errs, "evil", "no addon.xml")


def test_backup_case_variant_packages_folder_is_not_an_addon(check):
    _, errs = check({**rich_backup_members(), "Addons/Packages/old.zip": b"PK"})
    assert has(errs, "Packages") and not has(errs, "no addon.xml")


def test_backup_with_a_clean_case_variant_addon_passes(check):
    members = rich_backup_members()
    members["Addons/skin.estuary/addon.xml"] = members.pop("addons/skin.estuary/addon.xml")
    assert check(members)[1] == []


def test_packages_and_temp_folders_are_not_addons(check):
    _, errs = check({**good_backup_members(), "addons/packages/old.zip": b"PK", "addons/temp/x": b""})
    assert not has(errs, "no addon.xml") and not has(errs, "enable")


# ---- manifest settings -----------------------------------------------------------------------------


@pytest.mark.parametrize("setting", ["audiooutput.audiodevice", "videoscreen.resolution", "services.webserverpassword",
                                     "network.httpproxyusername", "services.devicename", "services.deviceuuid",
                                     "window.width", "addons.unknownsources"])
def test_device_setting_in_manifest_is_ignored(errors_for, setting):
    # the overlay never applies one, so a package made before the denylist grew stays valid
    assert errors_for(settings={setting: "x", "locale.country": "Greece"}) == []


def test_ordinary_manifest_settings_pass(errors_for):
    assert errors_for(settings={"lookandfeel.skin": "skin.estuary", "locale.country": "Australia (24h)"}) == []


def test_device_setting_in_backup_manifest_is_ignored(check):
    manifest, errs = check(rich_backup_members(settings={"services.deviceuuid": "123e4567-e89b-12d3-a456-426614174000",
                                                         "audiooutput.audiodevice": "x"}))
    assert errs == [] and manifest is not None


# ---- enable --------------------------------------------------------------------------


def test_backup_enable_need_not_match_addon_dirs(check):
    assert check(rich_backup_members(enable=["plugin.video.ghost"]))[1] == []


# ---- backups ---------------------------------------------------------------------------------------


def validate_backup(check, extra):
    members = rich_backup_members()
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
