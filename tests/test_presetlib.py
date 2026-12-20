import json
import os

import pytest

import hub_fakes  # noqa: F401  (puts tools/ on sys.path)
from hub_fakes import FakeNet
from presets_fixtures import NET, build_repo_root

from hublib.config import load_config
from hublib.feeds import FeedError
from presetlib.exclude import ExcludeError, excluded_settings, parse_exclude, read_exclude, without_excluded
from presetlib.indexes import Available, available_ids, near_miss, tiers_for_range
from presetlib.privacy import (device_id_settings, is_device_id, is_local_path, local_path_settings,
                               personal_problems, url_login_problems, without_device_ids, without_local_paths)


@pytest.fixture
def repo_root(tmp_path):
    return build_repo_root(str(tmp_path))


@pytest.fixture
def cfg(repo_root):
    return load_config(os.path.join(repo_root, "hub", "sources.json"))


@pytest.fixture
def omega(cfg):
    return next(t for t in cfg.tiers if t.name == "omega")


def test_tiers_for_range(repo_root):
    cfg = load_config(os.path.join(repo_root, "hub", "sources.json"))
    assert [t.name for t in tiers_for_range(cfg, "21.0.0", "21.89.99")] == ["omega"]
    assert [t.name for t in tiers_for_range(cfg, "21.90.0", "22.89.99")] == ["piers"]
    assert [t.name for t in tiers_for_range(cfg, "20.0.0", "21.89.99")] == ["nexus", "omega"]


def test_available_ids_union_of_builtin_hub_ours_and_official(repo_root, cfg, omega):
    a = available_ids(repo_root, cfg, omega, NET)
    assert a.tier == "omega"
    assert a.sources["plugin.video.umbrella"] == "hub:umbrella-omega-omega"
    assert a.sources["plugin.video.seren"] == "vagval:matrix"
    assert a.sources["skin.confluence"] == "official" and a.sources["skin.estuary"] == "builtin" and a.official_checked
    assert a.sources["plugin.video.alivegr"] == "hub:twilight0-main-omega"
    assert a.sources["repository.vagval"] == "vagval:repo"


def test_available_ids_reads_only_that_tiers_hub_dirs(repo_root, cfg):
    piers = next(t for t in cfg.tiers if t.name == "piers")
    a = available_ids(repo_root, cfg, piers, NET, offline=True)
    assert "plugin.video.umbrella" not in a.sources and "plugin.video.alivegr" not in a.sources
    assert a.sources["plugin.video.seren"] == "vagval:matrix"


def test_available_ids_offline_skips_the_official_index(repo_root, cfg, omega):
    net = FakeNet({})
    a = available_ids(repo_root, cfg, omega, net, offline=True)
    assert net.fetched == [] and not a.official_checked and "skin.confluence" not in a.sources


def test_an_unreadable_official_index_raises(repo_root, cfg, omega):
    with pytest.raises(FeedError):
        available_ids(repo_root, cfg, omega, FakeNet({}))


def test_near_miss_names_a_case_only_difference(repo_root, cfg, omega):
    assert near_miss(available_ids(repo_root, cfg, omega, NET), "plugin.video.AliveGR") == "plugin.video.alivegr"
    assert near_miss(available_ids(repo_root, cfg, omega, NET), "plugin.video.thecrew") == ""


def test_near_miss_of_a_plain_record():
    assert near_miss(Available("omega", {"Skin.X": "official", "skin.y": "builtin"}, True), "skin.x") == "Skin.X"


@pytest.mark.parametrize("value, expected", [
    ("/Users/x/Downloads", True), ("~/Pictures", True), ("\\\\nas\\media", True), ("C:\\Kodi", True),
    ("c:/kodi", True), ("  /srv/media", True), ("special://profile/x", False), ("x", False), ("", False),
    ("http://example.org/a", False), ("C:", False), (True, False),
    ("file:///Users/owner/Pictures", True), ("smb://nas/media", True), ("SMB://nas/media", True),
    ("nfs://192.168.1.5/volume1/video", True), ("NFS://nas/x", True), ("ftp://example.org/x", False),
])
def test_is_local_path(value, expected):
    assert is_local_path(value) is expected


def test_local_path_settings_and_without_local_paths_name_ids_only():
    values = {"z.dir": "/home/me", "a.dir": "D:\\Films", "keep": "special://home/x", "on": True}
    assert local_path_settings("skin.x", values) == ["skin.x:a.dir", "skin.x:z.dir"]
    assert without_local_paths(values) == {"keep": "special://home/x", "on": True}


FAKE_UUID = "123e4567-e89b-12d3-a456-426614174000"


@pytest.mark.parametrize("value, expected", [
    (FAKE_UUID, True), (FAKE_UUID.upper(), True), ("  %s\n" % FAKE_UUID, True),
    ("{%s}" % FAKE_UUID, False), ("uuid:" + FAKE_UUID, False), (FAKE_UUID + "0", False),
    ("a %s b" % FAKE_UUID, False), (FAKE_UUID.replace("-", ""), False), (FAKE_UUID[:-1], False),
    (FAKE_UUID.replace("a", "g"), False), ("", False), ("1920", False), (True, False),
])
def test_is_device_id_is_a_whole_uuid_value(value, expected):
    assert is_device_id(value) is expected


def test_device_id_settings_and_without_device_ids_name_ids_only():
    values = {"z.uuid": FAKE_UUID, "a.id": FAKE_UUID.upper(), "note": "id " + FAKE_UUID, "on": True, "n": "3"}
    assert device_id_settings("guisettings", values) == ["guisettings:a.id", "guisettings:z.uuid"]
    assert without_device_ids(values) == {"note": "id " + FAKE_UUID, "on": True, "n": "3"}


def test_personal_problems_name_filled_personal_ids_only():
    values = {"trakt.username": "someone", "OS_User_Name": "me", "contact.email": "a@b.c", "E-Mail": "a@b.c",
              "account.id": "1234-abcd", "account.enabled": "true", "account.count": "3", "email.blank": "  ",
              "username.shown": True, "theme": "dark"}
    assert personal_problems("plugin.video.x", values) == [
        "plugin.video.x:E-Mail", "plugin.video.x:OS_User_Name", "plugin.video.x:account.id",
        "plugin.video.x:contact.email", "plugin.video.x:trakt.username"]


def test_url_login_problems_name_any_scheme_with_a_user_part():
    values = {"src": "smb://owner:Hunter2@192.168.1.5/media/", "feed": "https://user@example.org/x",
              "list": "a.m3u, ftp://u:p@host/b", "Up": "HTTP://x:y@h", "plain": "https://example.org/@x",
              "mail": "me@example.org", "special": "special://profile/x", "blank": "", "on": True}
    assert url_login_problems("plugin.video.x", values) == [
        "plugin.video.x:Up", "plugin.video.x:feed", "plugin.video.x:list", "plugin.video.x:src"]


# ---- presets/exclude.json ----------------------------------------------------------------------------


def exclude_json(*settings, **over):
    doc = {"schema": 1, "settings": list(settings)}
    doc.update(over)
    return json.dumps(doc).encode("utf-8")


def test_exclude_names_listed_settings_and_any_addons_with_a_star():
    ex = parse_exclude(exclude_json("plugin.video.x:flag.done", "*:firsttimerun", "guisettings:general.x"))
    values = {"flag.done": "true", "firsttimerun": "false", "keep": "1", "on": True}
    assert excluded_settings(ex, "plugin.video.x", values) == ["plugin.video.x:firsttimerun",
                                                                "plugin.video.x:flag.done"]
    assert without_excluded(ex, "plugin.video.x", values) == {"keep": "1", "on": True}
    assert excluded_settings(ex, "skin.confluence", values) == ["skin.confluence:firsttimerun"]
    assert excluded_settings(ex, "plugin.video.y", values) == ["plugin.video.y:firsttimerun"]
    assert excluded_settings(ex, "guisettings", {"general.x": "1", "general.y": "2"}) == ["guisettings:general.x"]


def test_a_star_entry_does_not_cover_kodis_own_settings():
    ex = parse_exclude(exclude_json("*:firsttimerun"))
    assert excluded_settings(ex, "guisettings", {"firsttimerun": "1"}) == []


def test_exclude_ids_match_exactly():
    ex = parse_exclude(exclude_json("plugin.video.x:Flag"))
    assert excluded_settings(ex, "plugin.video.x", {"flag": "1", "Flag": "1"}) == ["plugin.video.x:Flag"]


def test_exclude_accepts_a_byte_order_mark_and_an_empty_list():
    assert excluded_settings(parse_exclude(b"\xef\xbb\xbf" + exclude_json()), "x.y", {"a": "1"}) == []


def test_a_missing_exclude_file_is_an_empty_list(tmp_path):
    ex = read_exclude(str(tmp_path / "exclude.json"))
    assert excluded_settings(ex, "skin.confluence", {"firsttimerun": "1"}) == []


def test_read_exclude_reads_the_file(tmp_path):
    path = tmp_path / "exclude.json"
    path.write_bytes(exclude_json("*:firsttimerun"))
    assert excluded_settings(read_exclude(str(path)), "skin.x", {"firsttimerun": "1"}) == ["skin.x:firsttimerun"]


@pytest.mark.parametrize("data", [
    b"{", b"[]", exclude_json(schema=2), exclude_json(schema=True), exclude_json(settings="x.y:z"),
    exclude_json(settings=None), exclude_json(1), exclude_json("no-colon"), exclude_json(":setting"),
    exclude_json("addon.id:"), exclude_json("bad id!:x"), b"\xff\xfe",
])
def test_a_malformed_exclude_file_raises(data):
    with pytest.raises(ExcludeError):
        parse_exclude(data)


def test_an_unreadable_exclude_file_raises(tmp_path):
    with pytest.raises(ExcludeError):
        read_exclude(str(tmp_path))  # a folder
