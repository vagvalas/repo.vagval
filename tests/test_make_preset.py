import json
import os
import shutil

import pytest
from helpers import preset_dict

import hub_fakes  # noqa: F401  (puts tools/ on sys.path)
from hub_fakes import FakeNet, addon_xml
from presets_fixtures import (CATEGORIES, GUISETTINGS, NET, TIERS, build_profile, build_repo_root, settings_xml,
                              write_addon, write_json, write_text)

import make_preset
from make_preset import (bump_version, merge_into, read_addon_settings, read_skin_settings, split_guisettings,
                         top_level_addons)
from vagval.core.fs import LocalFS
from vagval.core.presets import SkinPart, parse_presets, preset_from_dict
from vagval.core.reset import installed_addons


@pytest.fixture
def repo_root(tmp_path):
    return build_repo_root(str(tmp_path))


@pytest.fixture
def profile(tmp_path):
    return build_profile(str(tmp_path))


def make_args(profile, repo_root, *extra):
    return ["--profile", profile, "--preset", "confluence-gr", "--name", "Confluence GR", "--kodi", "21",
            "--layouts", "plugin.video.umbrella", "--repo-root", repo_root] + list(extra)


def preset_json(out):
    return json.loads(out.split("--- preset ---\n", 1)[1].split("--- end ---", 1)[0])


def printed(capsys):
    return preset_json(capsys.readouterr().out)


def presets_path(repo_root):
    return os.path.join(repo_root, "presets", "presets.json")


def categories(repo_root, **addons):
    doc = json.loads(json.dumps(CATEGORIES))
    doc["addons"].update(addons)
    for addon_id, category in list(doc["addons"].items()):
        if category is None:
            del doc["addons"][addon_id]
    write_json(os.path.join(repo_root, "presets", "categories.json"), doc)


def test_dry_run_prints_the_preset_and_writes_nothing(profile, repo_root, capsys):
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    p = preset_from_dict(printed(capsys))
    assert [a.id for a in p.addons] == ["plugin.video.alivegr", "plugin.video.seren", "plugin.video.umbrella",
                                        "service.subtitles.greeksubs"]
    assert [a.category for a in p.addons] == ["live", "movies", "movies", "subtitles"]
    assert p.skin == SkinPart("skin.confluence", {"autoscroll": True, "homepath": "x"}) and p.language == {}
    assert p.subtitles == {"subtitles.languages": "English,Greek", "subtitles.fontsize": "44"}
    assert p.kodi_settings == {"general.addonupdates": "2"} and (p.kodi_min, p.kodi_max) == ("21.0.0", "21.89.99")
    assert p.addon_layouts == {"plugin.video.umbrella": {"sources.timeout": "30"}}
    assert (p.id, p.name, p.version) == ("confluence-gr", "Confluence GR", "1.0.0")
    assert not os.path.exists(presets_path(repo_root))


def name_addon(profile, folder, name, requires=()):
    """Give the profile's addon folder an addon.xml whose name attribute is name."""
    imports = "".join('<import addon="%s"/>' % r for r in requires)
    write_text(os.path.join(profile, "addons", folder, "addon.xml"),
               '<addon id="%s" version="1.0.0" name="%s" provider-name="t"><requires>%s</requires></addon>'
               % (folder, name, imports))


def test_each_addon_gets_its_name_from_addon_xml_without_kodi_formatting(profile, repo_root, capsys):
    name_addon(profile, "plugin.video.umbrella", "[COLOR gold][B]Umbrella[/B][/COLOR]", ["script.module.requests"])
    name_addon(profile, "service.subtitles.greeksubs", "Greek[CR]Subs")
    name_addon(profile, "plugin.video.seren", "", ["context.seren"])
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    names = {a["id"]: a.get("name", "") for a in printed(capsys)["addons"]}
    assert names == {"plugin.video.alivegr": "plugin.video.alivegr",  # the fixture's addon.xml names it by its id
                     "plugin.video.seren": "", "plugin.video.umbrella": "Umbrella",
                     "service.subtitles.greeksubs": "Greek Subs"}


def test_a_hand_written_name_wins_over_addon_xml(profile, repo_root, capsys):
    name_addon(profile, "plugin.video.umbrella", "Umbrella", ["script.module.requests"])
    old = preset_dict(version="1.0.3")
    old["addons"][1]["name"] = "Umbrella (debrid)"
    write_json(presets_path(repo_root), {"schema": 1, "presets": [old]})
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 0
    names = {a["id"]: a.get("name", "") for a in printed(capsys)["addons"]}
    assert names["plugin.video.umbrella"] == "Umbrella (debrid)" and names["plugin.video.alivegr"] == "AliveGR"
    assert names["plugin.video.seren"] == "plugin.video.seren"  # not in the old entry: addon.xml's name


def test_dry_run_counts_what_it_left_out(profile, repo_root, capsys):
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    assert "1 login setting" in out and "3 device or remote-access settings" in out


def test_top_level_addons_only(profile):
    info = installed_addons(LocalFS(), profile)
    assert top_level_addons(info, frozenset({"inputstream.adaptive"})) == [
        "plugin.video.alivegr", "plugin.video.seren", "plugin.video.thecrew", "plugin.video.umbrella",
        "service.subtitles.greeksubs"]


def test_top_level_addons_leave_out_binary_unreadable_and_builtin_ones(profile):
    write_addon(profile, "inputstream.ffmpegdirect", files=["inputstream.ffmpegdirect.so"])
    write_text(os.path.join(profile, "addons", "plugin.video.broken", "addon.xml"), b"<addon")
    write_addon(profile, "script.module.certifi")
    write_addon(profile, "metadata.local")
    ids = top_level_addons(installed_addons(LocalFS(), profile), frozenset({"metadata.local"}))
    assert ids == ["plugin.video.alivegr", "plugin.video.seren", "plugin.video.thecrew", "plugin.video.umbrella",
                   "service.subtitles.greeksubs"]


def test_unknown_addons_are_reported_and_left_out(profile, repo_root, capsys):
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    assert "Not served by the Hub, our tiers or Kodi's repo for Kodi 21: plugin.video.thecrew" in out
    assert "plugin.video.thecrew" not in json.dumps(preset_json(out))


def test_case_only_near_miss_is_named(profile, repo_root, capsys):
    shutil.rmtree(os.path.join(profile, "addons", "plugin.video.alivegr"))
    write_addon(profile, "plugin.video.AliveGR", requires=["script.module.tulip"])
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    assert "plugin.video.AliveGR: did you mean plugin.video.alivegr?" in out
    assert "plugin.video.AliveGR" in out.split("Not served", 1)[1].splitlines()[0]
    assert [a["id"] for a in preset_json(out)["addons"]] == [
        "plugin.video.seren", "plugin.video.umbrella", "service.subtitles.greeksubs"]


def test_uncategorised_addons_stop_the_write(profile, repo_root, capsys):
    categories(repo_root, **{"plugin.video.seren": None})
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 3
    out = capsys.readouterr().out
    assert "No category for: plugin.video.seren" in out and "--- preset ---" not in out
    assert not os.path.exists(presets_path(repo_root))


def test_suspect_login_settings_are_refused_without_their_values(tmp_path, repo_root, capsys):
    profile = build_profile(str(tmp_path), umbrella_extra='    <setting id="realdebridtoken">zz-secret</setting>')
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 2
    out = capsys.readouterr().out
    assert "Settings that look like logins: plugin.video.umbrella:realdebridtoken" in out
    assert "zz-secret" not in out and "--- preset ---" not in out


def test_suspect_login_in_the_skin_settings_is_refused(profile, repo_root, capsys):
    write_text(os.path.join(profile, "userdata", "addon_data", "skin.confluence", "settings.xml"),
               settings_xml([("autoscroll", "true", False), ("weather.apikey", "k-123", False)]))
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 2
    out = capsys.readouterr().out
    assert "skin.confluence:weather.apikey" in out and "k-123" not in out
    assert not os.path.exists(presets_path(repo_root))


def test_a_blank_token_like_setting_is_dropped_not_refused(tmp_path, repo_root, capsys):
    profile = build_profile(str(tmp_path), umbrella_extra='    <setting id="realdebrid.token"></setting>')
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    assert "realdebrid.token" not in out
    assert "2 login settings" in out


def test_a_layout_setting_holding_a_local_path_is_dropped_without_its_value(tmp_path, repo_root, capsys):
    extra = '    <setting id="download.path">/Users/x/Downloads</setting>'
    profile = build_profile(str(tmp_path), umbrella_extra=extra)
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    assert "/Users/x/Downloads" not in out
    assert "Dropped settings holding a local path: plugin.video.umbrella:download.path" in out
    assert "download.path" not in json.dumps(preset_json(out)) and "1 local-path setting" in out


def test_windows_paths_are_dropped_and_special_paths_kept(tmp_path, repo_root, capsys):
    extra = ('    <setting id="win.folder">C:\\Kodi</setting>\n'
             '    <setting id="cache.folder">special://profile/x</setting>')
    profile = build_profile(str(tmp_path), umbrella_extra=extra)
    write_text(os.path.join(profile, "userdata", "addon_data", "skin.confluence", "settings.xml"),
               settings_xml([("autoscroll", "true", False), ("homepath", "x", False),
                             ("background.folder", "~/Pictures", False)]))
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    p = preset_from_dict(preset_json(out))
    assert p.addon_layouts["plugin.video.umbrella"] == {"sources.timeout": "30", "cache.folder": "special://profile/x"}
    assert p.skin.settings == {"autoscroll": "true", "homepath": "x"}
    assert "C:\\Kodi" not in out and "~/Pictures" not in out
    assert "plugin.video.umbrella:win.folder" in out and "skin.confluence:background.folder" in out


def test_personal_settings_are_refused_without_their_values(tmp_path, repo_root, capsys):
    profile = build_profile(str(tmp_path), umbrella_extra='    <setting id="trakt.username">someone</setting>')
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 2
    out = capsys.readouterr().out
    assert "Settings that look personal: plugin.video.umbrella:trakt.username" in out
    assert "someone" not in out and "--- preset ---" not in out
    assert not os.path.exists(presets_path(repo_root))


def test_a_switch_named_like_personal_data_is_kept(tmp_path, repo_root, capsys):
    profile = build_profile(str(tmp_path), umbrella_extra='    <setting id="account.enabled">true</setting>')
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    assert printed(capsys)["addon_layouts"]["plugin.video.umbrella"]["account.enabled"] == "true"


def test_skin_settings_the_wizard_cannot_set_are_skipped(profile, repo_root, capsys):
    write_text(os.path.join(profile, "userdata", "addon_data", "skin.confluence", "settings.xml"),
               '<settings version="2">\n'
               '    <setting id="autoscroll" type="bool">true</setting>\n'
               '    <setting id="home menu#1" type="string">Movies</setting>\n'
               "</settings>\n")
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    assert "Skipped skin settings the wizard can't set: home menu#1" in out
    assert preset_json(out)["skin"]["settings"] == {"autoscroll": True}


def test_login_ids_with_api_key_and_pass_spellings_are_refused(tmp_path, repo_root, capsys):
    extra = '    <setting id="tmdb.api.key">k-123</setting>\n    <setting id="rd.pass">p-456</setting>'
    profile = build_profile(str(tmp_path), umbrella_extra=extra)
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 2
    out = capsys.readouterr().out
    assert "Settings that look like logins: plugin.video.umbrella:rd.pass, plugin.video.umbrella:tmdb.api.key" in out
    assert "k-123" not in out and "p-456" not in out


@pytest.mark.parametrize("where", ["layout", "skin", "guisettings"])
def test_a_url_with_a_login_in_it_is_refused_without_its_value(tmp_path, repo_root, capsys, where):
    url = "smb://owner:Hunter2@192.168.1.5/media/"
    gui = GUISETTINGS + ([("videolibrary.source", url, False)] if where == "guisettings" else [])
    extra = '    <setting id="library.source">%s</setting>' % url if where == "layout" else ""
    profile = build_profile(str(tmp_path), guisettings=gui, umbrella_extra=extra)
    if where == "skin":
        write_text(os.path.join(profile, "userdata", "addon_data", "skin.confluence", "settings.xml"),
                   settings_xml([("autoscroll", "true", False), ("background.source", url, False)]))
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 2
    out = capsys.readouterr().out
    entry = {"layout": "plugin.video.umbrella:library.source", "skin": "skin.confluence:background.source",
             "guisettings": "guisettings:videolibrary.source"}[where]
    assert "Settings that look like logins: %s" % entry in out
    assert "Hunter2" not in out and "--- preset ---" not in out


def test_file_smb_and_nfs_values_are_local_paths(tmp_path, repo_root, capsys):
    extra = ('    <setting id="art.folder">file:///Users/owner/Pictures</setting>\n'
             '    <setting id="nas.share">smb://nas/media</setting>\n'
             '    <setting id="nas.video">NFS://192.168.1.5/volume1/video</setting>')
    profile = build_profile(str(tmp_path), umbrella_extra=extra)
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    assert preset_json(out)["addon_layouts"] == {"plugin.video.umbrella": {"sources.timeout": "30"}}
    assert ("Dropped settings holding a local path: plugin.video.umbrella:art.folder, plugin.video.umbrella:nas.share, "
            "plugin.video.umbrella:nas.video") in out
    assert "/Users/owner" not in out and "192.168.1.5" not in out and "3 local-path settings" in out


def test_kodi_settings_holding_local_paths_are_dropped(tmp_path, repo_root, capsys):
    gui = GUISETTINGS + [("videolibrary.moviesetsfolder", "/Users/owner/Movie Sets", False),
                         ("musiclibrary.artistsfolder", "C:\\Music\\Artists", False),
                         ("subtitles.downloadfolder", "~/subs", False)]
    profile = build_profile(str(tmp_path), guisettings=gui)
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    p = preset_from_dict(preset_json(out))
    assert p.kodi_settings == {"general.addonupdates": "2"}
    assert p.subtitles == {"subtitles.languages": "English,Greek", "subtitles.fontsize": "44"}
    assert ("Dropped settings holding a local path: guisettings:musiclibrary.artistsfolder, "
            "guisettings:subtitles.downloadfolder, guisettings:videolibrary.moviesetsfolder") in out
    assert "/Users/owner" not in out and "Artists" not in out and "3 local-path settings" in out


FAKE_UUID = "123e4567-e89b-12d3-a456-426614174000"


def test_settings_holding_a_device_id_are_dropped_without_their_values(tmp_path, repo_root, capsys):
    gui = GUISETTINGS + [("pvrmanager.backend.uuid", FAKE_UUID, False)]
    profile = build_profile(str(tmp_path), guisettings=gui,
                            umbrella_extra='    <setting id="device.id">%s</setting>' % FAKE_UUID.upper())
    write_text(os.path.join(profile, "userdata", "addon_data", "skin.confluence", "settings.xml"),
               settings_xml([("autoscroll", "true", False), ("homepath", "x", False),
                             ("widget.uuid", "  %s " % FAKE_UUID, False)]))
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    p = preset_from_dict(preset_json(out))
    assert p.kodi_settings == {"general.addonupdates": "2"}
    assert p.addon_layouts == {"plugin.video.umbrella": {"sources.timeout": "30"}}
    assert p.skin.settings == {"autoscroll": "true", "homepath": "x"}
    assert ("Dropped settings holding a device id: guisettings:pvrmanager.backend.uuid, "
            "plugin.video.umbrella:device.id, skin.confluence:widget.uuid") in out
    assert FAKE_UUID not in out.lower() and "3 device-id settings" in out


def test_device_uuid_and_window_size_are_device_settings(tmp_path, repo_root, capsys):
    gui = GUISETTINGS + [("services.deviceuuid", FAKE_UUID, False), ("window.width", "1920", False),
                         ("window.height", "1080", False)]
    profile = build_profile(str(tmp_path), guisettings=gui)
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    assert preset_from_dict(preset_json(out)).kodi_settings == {"general.addonupdates": "2"}
    assert FAKE_UUID not in out and "window." not in out and "6 device or remote-access settings" in out
    assert "0 device-id settings" in out


def exclude_file(path, *settings):
    write_json(path, {"schema": 1, "settings": list(settings)})
    return path


def test_settings_in_the_exclude_file_are_left_out(profile, repo_root, capsys):
    exclude_file(os.path.join(repo_root, "presets", "exclude.json"), "plugin.video.umbrella:sources.timeout",
                 "*:homepath", "guisettings:subtitles.fontsize", "*:general.addonupdates")
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    p = preset_from_dict(preset_json(out))
    assert p.addon_layouts == {"plugin.video.umbrella": {}} and p.skin.settings == {"autoscroll": True}
    assert p.subtitles == {"subtitles.languages": "English,Greek"}
    assert p.kodi_settings == {"general.addonupdates": "2"}  # "*" is any addon or skin, not Kodi's own settings
    assert ("Left out by presets/exclude.json: guisettings:subtitles.fontsize, plugin.video.umbrella:sources.timeout, "
            "skin.confluence:homepath") in out


def test_exclude_option_names_another_file(tmp_path, profile, repo_root, capsys):
    other = exclude_file(str(tmp_path / "mine.json"), "*:autoscroll")
    assert make_preset.main(make_args(profile, repo_root, "--exclude", other), net=NET) == 0
    out = capsys.readouterr().out
    assert preset_from_dict(preset_json(out)).skin.settings == {"homepath": "x"}
    assert "Left out by %s: skin.confluence:autoscroll" % other in out


def test_without_an_exclude_file_nothing_is_left_out_by_it(profile, repo_root, capsys):
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    assert "Left out by" not in capsys.readouterr().out


@pytest.mark.parametrize("data", ["{", '{"schema": 1, "settings": ["no-colon"]}'])
def test_a_malformed_exclude_file_is_a_problem(profile, repo_root, capsys, data):
    write_text(os.path.join(repo_root, "presets", "exclude.json"), data)
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 3
    out = capsys.readouterr().out
    assert "cannot use the exclude file" in out and "--- preset ---" not in out
    assert not os.path.exists(presets_path(repo_root))


def test_kodi_settings_that_look_like_logins_or_personal_data_are_refused(tmp_path, repo_root, capsys):
    gui = GUISETTINGS + [("weather.owm.apikey", "w-123", False), ("myradio.account", "someone", False)]
    profile = build_profile(str(tmp_path), guisettings=gui)
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 2
    out = capsys.readouterr().out
    assert "Settings that look like logins: guisettings:weather.owm.apikey" in out
    assert "Settings that look personal: guisettings:myradio.account" in out
    assert "w-123" not in out and "someone" not in out and not os.path.exists(presets_path(repo_root))


def test_parental_pin_and_smb_client_settings_never_appear(tmp_path, repo_root, capsys):
    gui = GUISETTINGS + [("pvrparental.enabled", "true", False), ("pvrparental.pin", "1234", False),
                         ("smb.workgroup", "HOME", False), ("smb.winsserver", "192.168.1.1", False)]
    profile = build_profile(str(tmp_path), guisettings=gui)
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    assert preset_from_dict(preset_json(out)).kodi_settings == {"general.addonupdates": "2"}
    assert "1234" not in out and "HOME" not in out and "7 device or remote-access settings" in out


def test_dependencies_are_named_as_left_out(profile, repo_root, capsys):
    write_addon(profile, "script.module.optional")
    write_text(os.path.join(profile, "addons", "plugin.video.thecrew", "addon.xml"),
               addon_xml("plugin.video.thecrew", "1.0.0", requires=[("script.module.optional", None, True)]))
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    out = capsys.readouterr().out
    assert ("Left out as dependencies: context.seren, script.module.optional, script.module.requests, "
            "script.module.tulip") in out


def test_keepmap_logins_are_dropped(profile, repo_root, capsys):
    make_preset.main(make_args(profile, repo_root), net=NET)
    assert "trakt.token" not in json.dumps(printed(capsys))


def test_device_and_remote_settings_never_appear(profile, repo_root, capsys):
    make_preset.main(make_args(profile, repo_root), net=NET)
    out = json.dumps(printed(capsys))
    assert "audiooutput" not in out and "services.webserver" not in out and "custompath" not in out


def test_write_merges_and_bumps_the_version(profile, repo_root, capsys):
    other = preset_dict(id="other", name="Other")
    old = preset_dict(version="1.0.3")  # hand-curated: addon names, replaces, a login hint and a description
    write_json(presets_path(repo_root), {"schema": 1, "presets": [other, old]})
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 0
    out = capsys.readouterr().out
    assert "Wrote confluence-gr v1.0.4 to %s" % presets_path(repo_root) in out
    shown = preset_json(out)
    assert shown["version"] == "1.0.4" and shown["description"] == old["description"]
    with open(presets_path(repo_root), "rb") as fh:
        presets, problems = parse_presets(fh.read())
    assert problems == [] and [p.id for p in presets] == ["other", "confluence-gr"]
    assert presets[0] == preset_from_dict(other) and presets[1].version == "1.0.4"
    assert presets[1] == preset_from_dict(shown)
    addons = {a.id: a for a in presets[1].addons}
    assert list(addons) == ["plugin.video.alivegr", "plugin.video.seren", "plugin.video.umbrella",
                            "service.subtitles.greeksubs"]
    assert (addons["plugin.video.alivegr"].name, addons["plugin.video.alivegr"].replaces) == (
        "AliveGR", ("plugin.video.AliveGR",))
    assert addons["plugin.video.umbrella"].login_hint == old["addons"][1]["login_hint"]
    assert addons["service.subtitles.greeksubs"].name == "GreekSubs"
    assert (addons["plugin.video.seren"].name, addons["plugin.video.seren"].replaces) == ("plugin.video.seren", ())
    assert presets[1].description == old["description"]

    with open(presets_path(repo_root), "rb") as fh:
        before = fh.read()
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 0
    out = capsys.readouterr().out
    assert "No changes; confluence-gr stays v1.0.4" in out and preset_json(out)["version"] == "1.0.4"
    with open(presets_path(repo_root), "rb") as fh:
        assert fh.read() == before


def test_carried_fields_alone_are_no_change(profile, repo_root, capsys):
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 0
    with open(presets_path(repo_root), encoding="utf-8") as fh:
        doc = json.load(fh)
    doc["presets"][0]["description"] = "Hand-written"
    doc["presets"][0]["addons"][0].update(name="AliveGR", replaces=["plugin.video.AliveGR"])
    write_json(presets_path(repo_root), doc)
    capsys.readouterr()
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 0
    out = capsys.readouterr().out
    assert "No changes; confluence-gr stays v1.0.0" in out
    assert preset_json(out)["description"] == "Hand-written"
    assert preset_json(out)["addons"][0]["replaces"] == ["plugin.video.AliveGR"]


def test_a_given_description_replaces_the_old_one(profile, repo_root, capsys):
    write_json(presets_path(repo_root), {"schema": 1, "presets": [preset_dict(version="1.0.3")]})
    assert make_preset.main(make_args(profile, repo_root, "--write", "--description", "New words"), net=NET) == 0
    with open(presets_path(repo_root), "rb") as fh:
        presets, _ = parse_presets(fh.read())
    assert (presets[0].description, presets[0].version) == ("New words", "1.0.4")
    assert presets[0].addons[0].replaces == ("plugin.video.AliveGR",)


def test_write_new_preset_starts_at_1_0_0(profile, repo_root, capsys):
    write_json(presets_path(repo_root), {"schema": 1, "presets": [preset_dict(id="other", version="4.2")]})
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 0
    assert "Wrote confluence-gr v1.0.0 to " in capsys.readouterr().out
    with open(presets_path(repo_root), "rb") as fh:
        presets, problems = parse_presets(fh.read())
    assert problems == [] and [(p.id, p.version) for p in presets] == [("other", "4.2"), ("confluence-gr", "1.0.0")]


def test_write_without_a_presets_file_creates_it(profile, repo_root, capsys):
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 0
    with open(presets_path(repo_root), "rb") as fh:
        presets, problems = parse_presets(fh.read())
    assert problems == [] and [(p.id, p.version) for p in presets] == [("confluence-gr", "1.0.0")]


def test_an_invalid_presets_file_is_never_overwritten(profile, repo_root, capsys):
    bad = preset_dict(id="other", version="1.x")
    write_json(presets_path(repo_root), {"schema": 1, "presets": [bad]})
    with open(presets_path(repo_root), "rb") as fh:
        before = fh.read()
    assert make_preset.main(make_args(profile, repo_root, "--write"), net=NET) == 3
    with open(presets_path(repo_root), "rb") as fh:
        assert fh.read() == before


def test_language_part_from_non_default_locale(tmp_path, repo_root, capsys):
    gui = [s for s in GUISETTINGS if not s[0].startswith("locale.")]
    gui += [("locale.language", "resource.language.el_gr", False), ("locale.country", "Greece", False),
            ("locale.subtitlelanguage", "Greek", False), ("locale.timezone", "Europe/Athens", True)]
    profile = build_profile(str(tmp_path), guisettings=gui)
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    p = preset_from_dict(printed(capsys))
    assert p.language == {"locale.language": "resource.language.el_gr", "locale.country": "Greece"}
    assert p.subtitles["locale.subtitlelanguage"] == "Greek"


def test_another_non_default_locale_brings_the_current_language(tmp_path, repo_root, capsys):
    gui = [s for s in GUISETTINGS if s[0] != "locale.country"] + [("locale.country", "Greece", False)]
    profile = build_profile(str(tmp_path), guisettings=gui)
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 0
    assert printed(capsys)["language"] == {"locale.language": "resource.language.en_gb", "locale.country": "Greece"}


def test_layouts_of_an_addon_that_is_not_installed_is_a_problem(profile, repo_root, capsys):
    argv = make_args(profile, repo_root)
    argv[argv.index("plugin.video.umbrella")] = "plugin.video.umbrella,plugin.video.nothere"
    assert make_preset.main(argv, net=NET) == 3
    assert "plugin.video.nothere" in capsys.readouterr().out


def test_offline_keeps_unverified_ids_and_says_so(profile, repo_root, capsys):
    categories(repo_root, **{"plugin.video.thecrew": "movies"})
    net = FakeNet({})
    assert make_preset.main(make_args(profile, repo_root, "--offline"), net=net) == 0
    out = capsys.readouterr().out
    assert net.fetched == []
    ids = [a["id"] for a in preset_json(out)["addons"]]
    assert "service.subtitles.greeksubs" in ids and "plugin.video.thecrew" in ids
    unverified = [line for line in out.splitlines() if "unverified" in line]
    assert len(unverified) == 1 and "plugin.video.thecrew, service.subtitles.greeksubs" in unverified[0]


def test_an_unreadable_official_index_is_a_problem(profile, repo_root, capsys):
    assert make_preset.main(make_args(profile, repo_root), net=FakeNet({})) == 3
    assert "mirrors.example/omega" in capsys.readouterr().out


def test_a_kodi_major_without_exactly_one_tier_is_a_problem(tmp_path, profile, capsys):
    repo_root = build_repo_root(str(tmp_path), tiers=[t for t in TIERS if t[0] != "piers"])
    argv = make_args(profile, repo_root)
    argv[argv.index("21")] = "22"
    assert make_preset.main(argv, net=NET) == 3
    assert "Kodi 22" in capsys.readouterr().out


def test_a_kodi_major_with_several_tiers_is_a_problem(tmp_path, profile, capsys):
    tiers = [("nexus", "19.90.0", "21.0.0")] + [t for t in TIERS if t[0] != "nexus"]
    repo_root = build_repo_root(str(tmp_path), tiers=tiers)
    assert make_preset.main(make_args(profile, repo_root), net=NET) == 3
    out = capsys.readouterr().out
    assert "Kodi 21" in out and "found 2: nexus, omega" in out and "--- preset ---" not in out


@pytest.mark.parametrize("change", [
    ["--kodi", "19"], ["--preset", "Bad Id"], ["--name", "  "], ["--bogus"],
])
def test_bad_options_are_problems(profile, repo_root, capsys, change):
    argv = make_args(profile, repo_root)
    if change[0] in argv:
        argv[argv.index(change[0]) + 1] = change[1]
    else:
        argv += change
    assert make_preset.main(argv, net=NET) == 3
    assert capsys.readouterr().out.strip()


def test_a_folder_that_is_not_a_kodi_home_is_a_problem(tmp_path, repo_root, capsys):
    assert make_preset.main(make_args(str(tmp_path), repo_root), net=NET) == 3
    assert "guisettings.xml" in capsys.readouterr().out


def test_bump_version():
    assert bump_version("1.0.3") == "1.0.4" and bump_version("2") == "3" and bump_version("1.9.9.9") == "1.9.9.10"


def test_read_skin_settings_types():
    data = (b'<settings version="2"><setting id="a" type="bool">true</setting>'
            b'<setting id="b" type="bool">false</setting><setting id="c" type="string">x</setting>'
            b'<setting id="d" type="string" /></settings>')
    assert read_skin_settings(data) == {"a": True, "b": False, "c": "x", "d": ""}


def test_read_addon_settings_v2_and_v1():
    v2 = b'<settings version="2"><setting id="a">1</setting><setting id="b" default="true">2</setting></settings>'
    v1 = b'<settings><setting id="a" value="1" /><setting id="b" value="" /></settings>'
    assert read_addon_settings(v2) == {"a": "1"}
    assert read_addon_settings(v1) == {"a": "1", "b": ""}


def test_split_guisettings():
    data = settings_xml(GUISETTINGS).encode("utf-8")
    skin, language, subtitles, kodi = split_guisettings(data)
    assert (skin, language) == ("skin.confluence", {})
    assert subtitles == {"subtitles.languages": "English,Greek", "subtitles.fontsize": "44"}
    assert kodi == {"general.addonupdates": "2"}
    assert split_guisettings(b'<settings version="2"></settings>') == ("skin.estuary", {}, {}, {})


def test_merge_into_replaces_in_place_and_bumps_only_on_a_real_change():
    mine = preset_from_dict(preset_dict(version="7.7"))
    doc, version, changed = merge_into(None, mine)
    assert (version, changed) == ("1.0.0", True)
    doc, version, changed = merge_into(doc, preset_from_dict(preset_dict(id="a", name="A")))
    assert (version, changed) == ("1.0.0", True)
    presets, _ = parse_presets(doc)
    assert [p.id for p in presets] == ["confluence-gr", "a"]
    same, version, changed = merge_into(doc, mine)
    assert (same, version, changed) == (doc, "1.0.0", False)
    newer = preset_from_dict(preset_dict(name="Renamed"))
    doc2, version, changed = merge_into(doc, newer)
    presets, _ = parse_presets(doc2)
    assert (version, changed) == ("1.0.1", True)
    assert [(p.id, p.name, p.version) for p in presets] == [("confluence-gr", "Renamed", "1.0.1"), ("a", "A", "1.0.0")]
