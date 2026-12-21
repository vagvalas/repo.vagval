import os

import pytest

from helpers import LockingFS, make_reset_home, preset_dict, read
from vagval.core.fs import LocalFS
from vagval.core.overlay import device_settings_only
from vagval.core.presets import part_keys, preset_from_dict
from vagval.core.reset import (
    BROKEN_SUFFIX,
    AddonInfo,
    KeepChoice,
    dependency_closure,
    full_preview,
    full_remove,
    installed_addons,
    keep_choice_for,
    plain_addon_name,
    smart_keep,
    smart_preview,
    smart_remove,
    user_facing,
)

fs = LocalFS()


def reset_home(tmp_path):
    """(home, temp, installed_addons) of a fresh make_reset_home."""
    home, temp = make_reset_home(tmp_path)
    return home, temp, installed_addons(fs, home)


def at(home, rel):
    return os.path.join(home, *rel.split("/"))


def test_make_reset_home_uses_the_fake_kodi_layout(tmp_path):
    home, temp = make_reset_home(tmp_path)
    assert (home, temp) == (str(tmp_path / "home"), str(tmp_path / "temp"))
    assert os.path.isfile(at(home, "userdata/guisettings.xml")) and os.path.isfile(at(temp, "kodi.log"))


# ---- the installed addons and their dependencies ----------------------------------------------------


def test_installed_addons_reads_ids_requires_binary_and_unreadable(tmp_path):
    home, temp, info = reset_home(tmp_path)
    assert info["plugin.video.umbrella"].requires == ("xbmc.python", "script.module.requests", "script.module.cocoscrapers")
    assert info["inputstream.adaptive"].binary and not info["broken.addon"].readable
    assert "no.addon.xml" not in info and "packages" not in info and len(info) == 16


def test_installed_addons_describes_each_folder(tmp_path):
    home, temp, info = reset_home(tmp_path)
    assert info["broken.addon"] == AddonInfo("broken.addon", "broken.addon", (), False, readable=False)
    assert info["plugin.video.alivegr"] == AddonInfo(
        "plugin.video.alivegr", "plugin.video.alivegr", ("script.module.tulip", "resource.images.alivegr.artwork"), False)
    assert not info["plugin.video.seren"].binary and info["plugin.video.seren"].readable


def test_installed_addons_keys_by_lower_cased_id_and_keeps_the_spelling(tmp_path):
    home = str(tmp_path)
    fs.write_bytes(at(home, "addons/plugin.video.AliveGR/addon.xml"), b'<addon id="plugin.video.AliveGR" version="1"/>')
    fs.write_bytes(at(home, "addons/Broken.Addon/addon.xml"), b"<addon id=")
    fs.write_bytes(at(home, "addons/temp/x/addon.xml"), b'<addon id="x" version="1"/>')
    info = installed_addons(fs, home)
    assert sorted(info) == ["broken.addon", "plugin.video.alivegr"]
    assert info["plugin.video.alivegr"].addon_id == "plugin.video.AliveGR"
    assert info["broken.addon"].addon_id == info["broken.addon"].folder == "Broken.Addon"


def test_installed_addons_of_a_home_without_addons_is_empty(tmp_path):
    assert installed_addons(fs, str(tmp_path)) == {}


# ---- names and user-facing addons ------------------------------------------------------------------


@pytest.mark.parametrize("raw, plain", [
    ("Umbrella", "Umbrella"),
    ("[COLOR gold][B]Umbrella[/B][/COLOR]", "Umbrella"),
    ("[color FF12A0C7]The[/color] [I]Crew[/I]", "The Crew"),
    ("[UPPERCASE]fen[/UPPERCASE] [LOWERCASE]LIGHT[/LOWERCASE] [CAPITALIZE]x[/CAPITALIZE]", "fen LIGHT x"),
    ("Subtitles[CR]Greek", "Subtitles Greek"),
    ("  a \t b \n c  ", "a b c"),
    ("[BOLD] stays [Not a tag]", "[BOLD] stays [Not a tag]"),
    ("", ""),
])  # fmt: skip
def test_plain_addon_name_strips_kodi_formatting_and_collapses_whitespace(raw, plain):
    assert plain_addon_name(raw) == plain


def test_installed_addons_read_the_plain_name(tmp_path):
    home = str(tmp_path)
    fs.write_bytes(at(home, "addons/plugin.video.umbrella/addon.xml"),
                   b'<addon id="plugin.video.umbrella" name="[COLOR gold]Umbrella[/COLOR]" version="1"/>')
    fs.write_bytes(at(home, "addons/script.module.six/addon.xml"), b'<addon id="script.module.six" version="1"/>')
    fs.write_bytes(at(home, "addons/broken.addon/addon.xml"), b"<addon id=")
    info = installed_addons(fs, home)
    assert info["plugin.video.umbrella"].name == "Umbrella" and info["plugin.video.umbrella"].label == "Umbrella"
    assert info["script.module.six"].name == "" and info["script.module.six"].label == "script.module.six"
    assert info["broken.addon"].name == "" and info["broken.addon"].label == "broken.addon"


@pytest.mark.parametrize("addon_id, shown", [
    ("plugin.video.umbrella", True), ("Plugin.Video.AliveGR", True), ("plugin.program.vagval", True),
    ("skin.confluence", True), ("pvr.iptvsimple", True), ("weather.multi", True),
    ("service.subtitles.greeksubs", True), ("script.logviewer", True), ("script.thecrew.artwork", True),
    ("script.module.requests", False), ("Script.Module.Six", False), ("script.common.plugin.cache", False),
    ("metadata.album.universal", False), ("metadata.common.fanart.tv", False), ("resource.images.alivegr.artwork", False),
    ("resource.language.el_gr", False), ("repository.vagval", False), ("context.seren", False),
    ("service.xbmc.versioncheck", False), ("inputstream.adaptive", False), ("vfs.sftp", False),
    ("audiodecoder.fluidsynth", False), ("audioencoder.flac", False), ("peripheral.joystick", False),
    ("game.libretro", False), ("imagedecoder.heif", False), ("kodi.binary.global.main", False),
    ("xbmc.python", False), ("scriptmodule.x", False),
])  # fmt: skip
def test_user_facing_addons_by_id(addon_id, shown):
    assert user_facing(addon_id) is shown


def test_full_preview_lists_what_a_full_reset_removes_and_the_system_addons_that_stay(tmp_path):
    home, temp, info = reset_home(tmp_path)
    removed, system = full_preview(info)
    assert system == ["broken.addon", "inputstream.adaptive"]
    assert removed == ["plugin.video.alivegr", "plugin.video.seren", "plugin.video.umbrella",
                       "resource.images.alivegr.artwork", "resource.language.el_gr", "script.module.cocoscrapers",
                       "script.module.requests", "script.module.six", "script.module.skinhelper", "script.module.tulip",
                       "skin.confluence"]
    full_remove(fs, home, temp)
    left = {name.lower() for name in os.listdir(at(home, "addons"))}
    assert left == {"plugin.program.vagval", "repository.vagval", "script.module.certifi"} | set(system)
    assert not left & {r.lower() for r in removed}


def test_full_preview_spells_ids_as_addon_xml_does_and_sorts_ignoring_case():
    installed = {
        "plugin.video.alivegr": AddonInfo("plugin.video.AliveGR", "plugin.video.AliveGR", (), False),
        "plugin.video.b": AddonInfo("plugin.video.b", "plugin.video.b", (), False),
        "pvr.x": AddonInfo("pvr.X", "pvr.X", (), True),
        "plugin.program.vagval": AddonInfo("plugin.program.vagval", "plugin.program.vagval", (), False),
    }
    assert full_preview(installed) == (["plugin.video.AliveGR", "plugin.video.b"], ["pvr.X"])


def test_dependency_closure_follows_installed_requires_only(tmp_path):
    home, temp, info = reset_home(tmp_path)
    assert dependency_closure(["plugin.video.alivegr"], info) == {
        "plugin.video.alivegr", "script.module.tulip", "script.module.six", "resource.images.alivegr.artwork"}


def test_dependency_closure_survives_a_cycle():
    a = AddonInfo("a.x", "a.x", ("b.x",), False); b = AddonInfo("b.x", "b.x", ("a.x",), False)
    assert dependency_closure(["a.x"], {"a.x": a, "b.x": b}) == {"a.x", "b.x"}


def test_dependency_closure_ignores_empty_and_missing_roots_and_reads_requires_case_insensitively():
    a = AddonInfo("a.x", "a.x", ("B.X", "xbmc.python"), False); b = AddonInfo("B.x", "B.x", (), False)
    assert dependency_closure(["", "A.X", "skin.estuary"], {"a.x": a, "b.x": b}) == {"a.x", "b.x"}


# ---- what a smart reset keeps -----------------------------------------------------------------------


def test_keep_choice_for_unticked_parts():
    p = preset_from_dict(preset_dict())
    assert keep_choice_for(p, {"addon:plugin.video.umbrella", "language"}, "skin.confluence") == KeepChoice(
        skin="skin.confluence", languages=False, addons=("plugin.video.alivegr", "service.subtitles.greeksubs"))
    assert keep_choice_for(p, part_keys(p), "skin.confluence") == KeepChoice()
    assert keep_choice_for(preset_from_dict(preset_dict(skin=None)), [], "skin.x").skin == "skin.x"


def test_smart_keep_always_keeps_wizard_repo_certifi_binary_and_unreadable(tmp_path):
    home, temp, info = reset_home(tmp_path)
    assert smart_keep(info, KeepChoice()) == {"plugin.program.vagval", "repository.vagval", "script.module.certifi",
                                              "inputstream.adaptive", "broken.addon"}


def test_smart_keep_keeps_unticked_skin_languages_and_rows_with_their_dependencies(tmp_path):
    home, temp, info = reset_home(tmp_path)
    keep = smart_keep(info, KeepChoice(skin="skin.confluence", languages=True, addons=("plugin.video.alivegr",)))
    assert {"skin.confluence", "script.module.skinhelper", "resource.language.el_gr", "plugin.video.alivegr",
            "script.module.tulip", "script.module.six", "resource.images.alivegr.artwork"} <= keep
    assert "plugin.video.umbrella" not in keep


def test_smart_keep_compares_ids_case_insensitively():  # Review Focus 1
    old = AddonInfo("plugin.video.AliveGR", "plugin.video.AliveGR", (), False)
    assert "plugin.video.alivegr" in smart_keep({"plugin.video.alivegr": old}, KeepChoice(addons=("plugin.video.alivegr",)))


def test_smart_keep_keeps_the_current_skin_even_when_kodi_bundles_it(tmp_path):
    # Estuary lives in Kodi's own addons folder, not home/addons: its addon_data must still stay (spec §6.4a).
    home, temp, info = reset_home(tmp_path)
    keep = smart_keep(info, KeepChoice(skin="skin.Estuary"))
    assert keep == {"plugin.program.vagval", "repository.vagval", "script.module.certifi", "inputstream.adaptive",
                    "broken.addon", "skin.estuary"}
    assert smart_preview(info, keep)[1] == []


def test_smart_preview_lists_removed_and_user_kept_addons(tmp_path):
    home, temp, info = reset_home(tmp_path)
    removed, kept = smart_preview(info, smart_keep(info, KeepChoice(addons=("plugin.video.alivegr",))))
    assert removed == ["plugin.video.seren", "plugin.video.umbrella", "resource.language.el_gr", "script.module.cocoscrapers",
                       "script.module.requests", "script.module.skinhelper", "skin.confluence"]
    assert kept == ["plugin.video.alivegr", "resource.images.alivegr.artwork", "script.module.six", "script.module.tulip"]


def test_smart_preview_spells_ids_as_addon_xml_does_and_sorts_ignoring_case():
    installed = {
        "plugin.video.alivegr": AddonInfo("plugin.video.AliveGR", "plugin.video.AliveGR", (), False),
        "plugin.video.b": AddonInfo("plugin.video.b", "plugin.video.b", (), False),
        "plugin.video.c": AddonInfo("plugin.video.C", "plugin.video.C", (), False),
        "plugin.video.d": AddonInfo("plugin.video.d", "plugin.video.d", (), False),
    }
    assert smart_preview(installed, {"plugin.video.b", "plugin.video.d"}) == (
        ["plugin.video.AliveGR", "plugin.video.C"], ["plugin.video.b", "plugin.video.d"])


# ---- smart removal ----------------------------------------------------------------------------------


def test_smart_remove_removes_addons_and_their_data_but_keeps_the_library(tmp_path):
    home, temp, info = reset_home(tmp_path)
    before = read(os.path.join(home, "userdata", "guisettings.xml"))
    report = smart_remove(fs, home, temp, smart_keep(info, KeepChoice(addons=("plugin.video.alivegr",))))
    gone = ["addons/plugin.video.umbrella", "addons/skin.confluence", "addons/no.addon.xml", "addons/packages/old.zip",
            "userdata/addon_data/plugin.video.umbrella", "userdata/addon_data/skin.confluence",
            "userdata/addon_data/plugin.video.seren", "userdata/Thumbnails/0/a.jpg", "userdata/Database/Textures13.db"]
    stay = ["addons/plugin.video.alivegr", "addons/inputstream.adaptive", "addons/broken.addon",
            "userdata/addon_data/plugin.video.alivegr", "userdata/addon_data/plugin.program.vagval/keep.txt",
            "userdata/addon_data/plugin.video.gone",  # a leftover: no addon in home/addons, so not this reset's to remove
            "userdata/addon_data/inputstream.adaptive", "userdata/Database/MyVideos131.db", "userdata/Database/MyMusic83.db",
            "userdata/Database/Addons33.db", "userdata/favourites.xml", "userdata/sources.xml", "userdata/keymaps/keyboard.xml"]
    assert not [p for p in gone if os.path.exists(os.path.join(home, p))]
    assert not [p for p in stay if not os.path.exists(os.path.join(home, p))]
    assert read(os.path.join(home, "userdata", "guisettings.xml")) == before
    assert not os.path.exists(os.path.join(temp, "cache.tmp")) and os.path.exists(os.path.join(temp, "kodi.log"))
    assert sorted(report.removed_addons) == ["plugin.video.seren", "plugin.video.umbrella", "resource.language.el_gr",
        "script.module.cocoscrapers", "script.module.requests", "script.module.skinhelper", "skin.confluence"]


def test_smart_remove_empties_packages_and_temp_without_listing_them(tmp_path):
    home, temp, info = reset_home(tmp_path)
    fs.write_bytes(at(home, "addons/temp/xbmc.python/addon.xml"), b'<addon id="xbmc.python" version="1"/>')
    report = smart_remove(fs, home, temp, smart_keep(info, KeepChoice()))
    assert os.listdir(at(home, "addons/packages")) == [] and os.listdir(at(home, "addons/temp")) == []
    assert not {"packages", "temp", "xbmc.python", "no.addon.xml"} & {a.lower() for a in report.removed_addons}
    assert report.locked == [at(home, "addons/broken.addon")]  # kept because its addon.xml is unusable, as wipe_home does


def test_smart_remove_keeps_the_unticked_skin_with_its_data_and_dependencies(tmp_path):
    home, temp, info = reset_home(tmp_path)
    smart_remove(fs, home, temp, smart_keep(info, KeepChoice(skin="skin.confluence", languages=True)))
    stay = ["addons/skin.confluence", "addons/script.module.skinhelper", "addons/resource.language.el_gr",
            "userdata/addon_data/skin.confluence/settings.xml"]
    assert not [p for p in stay if not os.path.exists(at(home, p))]
    assert not os.path.exists(at(home, "addons/plugin.video.alivegr"))


def test_smart_remove_keeps_a_bundled_skins_data_when_skin_is_unticked(tmp_path):
    home, temp, info = reset_home(tmp_path)
    fs.write_bytes(at(home, "userdata/addon_data/skin.estuary/settings.xml"), b'<settings version="2" />')
    smart_remove(fs, home, temp, smart_keep(info, KeepChoice(skin="skin.estuary")))
    assert os.path.exists(at(home, "userdata/addon_data/skin.estuary/settings.xml"))


def test_smart_remove_compares_folders_and_keep_case_insensitively(tmp_path):  # Review Focus 1
    home, temp = make_reset_home(tmp_path)
    fs.rmtree(at(home, "addons/plugin.video.alivegr"))
    fs.write_bytes(at(home, "addons/plugin.video.AliveGR/addon.xml"), b'<addon id="plugin.video.AliveGR" version="1"/>')
    fs.write_bytes(at(home, "userdata/addon_data/plugin.video.AliveGR/settings.xml"), b'<settings version="2" />')
    fs.write_bytes(at(home, "addons/Plugin.Video.Old/addon.xml"), b'<addon id="Plugin.Video.Old" version="1"/>')
    fs.write_bytes(at(home, "userdata/addon_data/plugin.video.OLD/settings.xml"), b'<settings version="2" />')
    keep = smart_keep(installed_addons(fs, home), KeepChoice(addons=("plugin.video.alivegr",)))
    report = smart_remove(fs, home, temp, {k.upper() for k in keep})
    assert os.path.exists(at(home, "addons/plugin.video.AliveGR/addon.xml"))
    assert os.path.exists(at(home, "userdata/addon_data/plugin.video.AliveGR/settings.xml"))
    assert os.path.exists(at(home, "addons/repository.vagval")) and os.path.exists(at(home, "addons/script.module.certifi"))
    assert not os.path.exists(at(home, "addons/Plugin.Video.Old")) and "Plugin.Video.Old" in report.removed_addons
    assert not os.path.exists(at(home, "userdata/addon_data/plugin.video.OLD"))


def test_smart_remove_deletes_addon_data_only_of_the_addons_it_removes(tmp_path):
    # Linux and LibreELEC install binary addons (pvr.iptvsimple) in Kodi's own addons folder, outside the home: their
    # addon_data, like a leftover's, has no addon in home/addons and is not the reset's to remove.
    home, temp, info = reset_home(tmp_path)
    fs.write_bytes(at(home, "userdata/addon_data/pvr.iptvsimple/instance-settings-1.xml"), b'<settings version="2" />')
    keep = smart_keep(info, KeepChoice(addons=("plugin.video.alivegr",)))
    removed, kept = smart_preview(info, keep)
    report = smart_remove(fs, home, temp, keep)
    assert sorted(os.listdir(at(home, "userdata/addon_data"))) == ["inputstream.adaptive", "plugin.program.vagval",
        "plugin.video.alivegr", "plugin.video.gone", "pvr.iptvsimple"]
    assert os.path.exists(at(home, "userdata/addon_data/pvr.iptvsimple/instance-settings-1.xml"))
    assert removed == sorted(report.removed_addons, key=str.lower) and "pvr.iptvsimple" not in removed + kept


def test_smart_remove_never_removes_protected_binary_or_unreadable_addons(tmp_path):
    # Whatever keep says: the wizard, its repository and certifi, this device's binary addons and folders whose
    # addon.xml cannot be read stay, as wipe_home keeps them.
    home, temp = make_reset_home(tmp_path)
    fs.delete(at(home, "addons/plugin.program.vagval/addon.xml"))
    os.rename(at(home, "addons/repository.vagval"), at(home, "addons/repository.vagval-master"))  # a hand-extracted zip
    report = smart_remove(fs, home, temp, set())
    assert sorted(os.listdir(at(home, "addons"))) == ["broken.addon", "inputstream.adaptive", "packages",
        "plugin.program.vagval", "repository.vagval-master", "script.module.certifi"]
    assert sorted(os.listdir(at(home, "userdata/addon_data"))) == ["inputstream.adaptive", "plugin.program.vagval",
                                                                  "plugin.video.gone"]
    assert at(home, "addons/broken.addon") in report.locked


def test_smart_remove_reports_locked_files_and_carries_on(tmp_path):
    home, temp, info = reset_home(tmp_path)
    keep = smart_keep(info, KeepChoice(addons=("plugin.video.alivegr",)))
    report = smart_remove(LockingFS({"settings.xml"}), home, temp, keep)
    assert at(home, "userdata/addon_data/plugin.video.umbrella/settings.xml") in report.locked
    assert not os.path.exists(at(home, "addons/plugin.video.umbrella"))
    assert "plugin.video.umbrella" in report.removed_addons
    assert not os.path.exists(at(temp, "cache.tmp")) and not os.path.exists(at(home, "userdata/Thumbnails/0/a.jpg"))


# ---- FULL removal -----------------------------------------------------------------------------------


def test_full_remove_leaves_only_protected_binary_and_device_settings(tmp_path):
    home, temp, info = reset_home(tmp_path)
    original = read(os.path.join(home, "userdata", "guisettings.xml"))
    full_remove(fs, home, temp)
    assert sorted(os.listdir(os.path.join(home, "addons"))) == ["broken.addon", "inputstream.adaptive",
        "plugin.program.vagval", "repository.vagval", "script.module.certifi"]
    assert sorted(os.listdir(os.path.join(home, "userdata"))) == ["Database", "addon_data", "guisettings.xml"]
    assert os.listdir(os.path.join(home, "userdata", "Database")) == ["Addons33.db"]
    assert read(os.path.join(home, "userdata", "guisettings.xml")) == device_settings_only(original)


def test_full_remove_keeps_only_the_wizards_data_and_empties_the_cache(tmp_path):
    home, temp = make_reset_home(tmp_path)
    report = full_remove(fs, home, temp)
    assert os.listdir(at(home, "userdata/addon_data")) == ["plugin.program.vagval"]
    assert os.path.exists(at(home, "userdata/addon_data/plugin.program.vagval/keep.txt"))
    assert sorted(os.listdir(temp)) == ["kodi.log"]
    assert report.locked == [at(home, "addons/broken.addon")] and not os.path.exists(at(home, "userdata/guisettings.xml" + BROKEN_SUFFIX))


@pytest.mark.parametrize("broken", [b"<settings", b'<?xml version="1.0" encoding="no-such-codec"?><settings/>'])
def test_full_remove_with_a_broken_guisettings_keeps_it_aside(tmp_path, broken):
    home, temp = make_reset_home(tmp_path)
    fs.write_bytes(at(home, "userdata/guisettings.xml"), broken)
    full_remove(fs, home, temp)
    assert read(at(home, "userdata/guisettings.xml" + BROKEN_SUFFIX)) == broken
    assert read(at(home, "userdata/guisettings.xml")) == device_settings_only(None)


def test_full_remove_without_guisettings_writes_an_empty_one(tmp_path):
    home, temp = make_reset_home(tmp_path)
    fs.delete(at(home, "userdata/guisettings.xml"))
    full_remove(fs, home, temp)
    assert read(at(home, "userdata/guisettings.xml")) == device_settings_only(None)
    assert not os.path.exists(at(home, "userdata/guisettings.xml" + BROKEN_SUFFIX))
