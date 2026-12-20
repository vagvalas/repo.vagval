import json
import os

import pytest
from helpers import preset_dict

import hub_fakes  # noqa: F401  (puts tools/ on sys.path)
from hub_fakes import FakeNet
from presets_fixtures import CATEGORIES, NET, build_repo_root, write_json

import check_presets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def repo_root(tmp_path):
    root = build_repo_root(str(tmp_path))
    publish(root, preset_dict())
    return root


def publish(root, *presets):
    write_json(os.path.join(root, "presets", "presets.json"), {"schema": 1, "presets": list(presets)})


def run(root, capsys, *extra, net=NET):
    code = check_presets.main(["--repo-root", root] + list(extra), net=net)
    return code, capsys.readouterr().out


def addons_with(*extra):
    return preset_dict()["addons"] + list(extra)


def test_good_presets_pass(repo_root, capsys):
    assert check_presets.main(["--repo-root", repo_root], net=NET) == 0 and "OK: 1 presets" in capsys.readouterr().out


def test_schema_problem_fails(repo_root, capsys):
    publish(repo_root, preset_dict(version="1.x"))
    code, out = run(repo_root, capsys)
    assert code == 1 and "confluence-gr" in out


def test_unresolvable_id_fails_per_tier(repo_root, capsys):
    publish(repo_root, preset_dict(addons=addons_with({"id": "plugin.video.nothere", "category": "live"})))
    code, out = run(repo_root, capsys)
    assert code == 1 and "confluence-gr: plugin.video.nothere isn't served for Kodi tier omega" in out


def test_case_only_id_fails_with_a_hint(repo_root, capsys):
    publish(repo_root, preset_dict(addons=[{"id": "plugin.video.AliveGR", "category": "live"}]))
    code, out = run(repo_root, capsys)
    assert code == 1 and "(did you mean plugin.video.alivegr?)" in out


def test_login_in_a_layout_fails(repo_root, capsys):
    publish(repo_root, preset_dict(addon_layouts={"plugin.video.umbrella": {"trakt.token": "abc"}}))
    code, out = run(repo_root, capsys)
    assert code == 1 and "login setting plugin.video.umbrella:trakt.token" in out
    assert "abc" not in out


def test_suspect_in_skin_settings_fails(repo_root, capsys):
    publish(repo_root, preset_dict(skin={"id": "skin.confluence", "settings": {"session_key": "abcd"}}))
    code, out = run(repo_root, capsys)
    assert code == 1 and "login setting skin.confluence:session_key" in out and "abcd" not in out


def test_device_setting_fails_once(repo_root, capsys):
    publish(repo_root, preset_dict(kodi_settings={"audiooutput.audiodevice": "X"}))
    code, out = run(repo_root, capsys)
    assert code == 1 and out.count("audiooutput.audiodevice") == 1


def test_unknown_category_fails(repo_root, capsys):
    publish(repo_root, preset_dict(addons=[{"id": "plugin.video.alivegr", "category": "music"}]))
    code, out = run(repo_root, capsys)
    assert code == 1 and "music" in out


def test_categories_file_itself_is_checked(repo_root, capsys):
    doc = json.loads(json.dumps(CATEGORIES))
    doc["addons"]["plugin.video.alivegr"] = "music"
    write_json(os.path.join(repo_root, "presets", "categories.json"), doc)
    code, out = run(repo_root, capsys)
    assert code == 1 and "plugin.video.alivegr" in out and "music" in out


def test_categories_ids_must_be_unique_and_well_formed(repo_root, capsys):
    doc = json.loads(json.dumps(CATEGORIES))
    doc["categories"] += ["live", "Bad Id"]
    write_json(os.path.join(repo_root, "presets", "categories.json"), doc)
    code, out = run(repo_root, capsys)
    assert code == 1 and "duplicate category live" in out and "Bad Id" in out


def test_official_index_unreachable_fails_loudly(repo_root, capsys):
    assert check_presets.main(["--repo-root", repo_root], net=FakeNet({})) == 1
    assert "cannot read Kodi's official index for omega" in capsys.readouterr().out


def test_offline_warns_about_unverified_ids_and_passes(repo_root, capsys):
    assert check_presets.main(["--repo-root", repo_root, "--offline"], net=FakeNet({})) == 0
    assert "unverified" in capsys.readouterr().out


def test_offline_never_makes_a_network(repo_root, capsys, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("Net() made")
    monkeypatch.setattr(check_presets, "Net", boom)
    assert check_presets.main(["--repo-root", repo_root, "--offline"]) == 0


def test_replacing_a_protected_addon_fails(repo_root, capsys):
    publish(repo_root, preset_dict(addons=[{"id": "plugin.video.alivegr", "category": "live",
                                            "replaces": ["Plugin.Program.VagVal"]}]))
    code, out = run(repo_root, capsys)
    assert code == 1 and "confluence-gr: plugin.video.alivegr replaces a protected addon plugin.program.vagval" in out


def test_local_path_in_a_layout_fails(repo_root, capsys):
    publish(repo_root, preset_dict(addon_layouts={"plugin.video.umbrella": {"sources.dir": "/Users/x"}}))
    code, out = run(repo_root, capsys)
    assert code == 1 and "confluence-gr: local path in plugin.video.umbrella:sources.dir" in out
    assert "/Users/x" not in out


def test_url_login_in_kodi_settings_fails_without_the_value(repo_root, capsys):
    publish(repo_root, preset_dict(kodi_settings={"general.share": "smb://u:p@h/x"}))
    code, out = run(repo_root, capsys)
    assert code == 1 and "login setting guisettings:general.share" in out and "p@h" not in out
    assert "local path" not in out


def test_personal_skin_setting_fails(repo_root, capsys):
    publish(repo_root, preset_dict(skin={"id": "skin.confluence", "settings": {"trakt.username": "bob"}}))
    code, out = run(repo_root, capsys)
    assert code == 1 and "personal setting skin.confluence:trakt.username" in out and "bob" not in out


FAKE_UUID = "123e4567-e89b-12d3-a456-426614174000"


@pytest.mark.parametrize("over, where", [
    ({"kodi_settings": {"pvrmanager.backend.uuid": FAKE_UUID}}, "guisettings:pvrmanager.backend.uuid"),
    ({"addon_layouts": {"plugin.video.umbrella": {"device.id": FAKE_UUID.upper()}}}, "plugin.video.umbrella:device.id"),
    ({"skin": {"id": "skin.confluence", "settings": {"widget.uuid": " %s " % FAKE_UUID}}},
     "skin.confluence:widget.uuid"),
])
def test_a_device_id_fails_without_the_value(repo_root, capsys, over, where):
    publish(repo_root, preset_dict(**over))
    code, out = run(repo_root, capsys)
    assert code == 1 and "confluence-gr: device id in %s" % where in out and FAKE_UUID not in out.lower()


@pytest.mark.parametrize("setting, value", [("services.deviceuuid", FAKE_UUID), ("window.width", "1920")])
def test_device_uuid_and_window_size_are_device_settings_in_a_preset(repo_root, capsys, setting, value):
    publish(repo_root, preset_dict(kodi_settings={setting: value}))
    code, out = run(repo_root, capsys)
    assert code == 1 and "kodi_settings: %s is a device or remote-access setting" % setting in out
    assert value not in out


def exclude_file(path, *settings):
    write_json(path, {"schema": 1, "settings": list(settings)})
    return path


def test_an_excluded_setting_fails_without_its_value(repo_root, capsys):
    exclude_file(os.path.join(repo_root, "presets", "exclude.json"), "plugin.video.umbrella:appearance.theme",
                 "*:autoscroll", "guisettings:lookandfeel.font", "*:general.addonupdates")
    code, out = run(repo_root, capsys)
    assert code == 1
    assert "confluence-gr: excluded setting plugin.video.umbrella:appearance.theme" in out
    assert "confluence-gr: excluded setting skin.confluence:autoscroll" in out
    assert "confluence-gr: excluded setting guisettings:lookandfeel.font" in out
    assert "general.addonupdates" not in out and "Arial" not in out


def test_exclude_option_names_another_file(tmp_path, repo_root, capsys):
    other = exclude_file(str(tmp_path / "mine.json"), "plugin.video.umbrella:sources.timeout")
    code, out = run(repo_root, capsys, "--exclude", other)
    assert code == 1 and "confluence-gr: excluded setting plugin.video.umbrella:sources.timeout" in out


@pytest.mark.parametrize("data", ["[1]", '{"schema": 1, "settings": [":x"]}'])
def test_a_malformed_exclude_file_fails(repo_root, capsys, data):
    with open(os.path.join(repo_root, "presets", "exclude.json"), "w", encoding="utf-8") as fh:
        fh.write(data)
    code, out = run(repo_root, capsys)
    assert code == 1 and "exclude.json" in out and "OK:" not in out


def test_workflow_runs_the_check():
    wf = open(os.path.join(ROOT, ".github", "workflows", "wizard-ci.yml"), encoding="utf-8").read()
    assert "python tools/check_presets.py --repo-root ." in wf and "presets/**" in wf and "check_build" not in wf
    assert "wizard/**" in wf and "hub/**" in wf
