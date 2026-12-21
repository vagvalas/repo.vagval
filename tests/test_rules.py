import os

import pytest

from vagval.core.rules import (
    DEVICE_SETTING_PATTERNS,
    PRIVATE_SETTING_PATTERNS,
    PROTECTED_ADDONS,
    addon_id,
    backup_path_violation,
    is_addon_database,
    is_binary_addon,
    is_device_setting,
    is_excluded_setting,
    is_repository_addon,
    is_safe_member,
)

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "addon_xml")


def fx(name):
    with open(os.path.join(FIXTURES, name + ".xml"), "rb") as fh:
        return fh.read()


def xml_with_platform(platform):
    return (
        '<addon id="x.y" version="1.0.0"><extension point="xbmc.addon.metadata">'
        "<platform>%s</platform></extension></addon>" % platform
    ).encode("utf-8")


def test_protected_addons():
    assert PROTECTED_ADDONS == ("plugin.program.vagval", "script.module.certifi", "repository.vagval")


def test_addon_id():
    assert addon_id(fx("plugin.video.seren")) == "plugin.video.seren"
    assert addon_id(fx("skin.estuary")) == "skin.estuary"


@pytest.mark.parametrize("data", [b"", b"<addon", b"<other id='x'/>", b"<addon version='1'/>", b"<addon id=' '/>"])
def test_addon_id_rejects_bad_xml(data):
    with pytest.raises(ValueError):
        addon_id(data)


def test_windows_inputstream_is_binary():
    assert is_binary_addon(fx("inputstream.adaptive"), ["addon.xml", "inputstream.adaptive.dll"])


def test_inputstream_manifest_alone_is_binary():
    # library_windows= and <platform>windows-x86_64</platform> each give it away
    assert is_binary_addon(fx("inputstream.adaptive"), [])


def test_seren_is_not_binary():
    assert not is_binary_addon(fx("plugin.video.seren"), ["addon.xml", "seren.py"])


def test_estuary_and_repository_are_not_binary():
    assert not is_binary_addon(fx("skin.estuary"), ["addon.xml", "xml/Home.xml"])
    assert not is_binary_addon(fx("repository.vagval"), ["addon.xml"])


def test_stray_native_file_is_binary():
    assert is_binary_addon(fx("plugin.video.seren"), ["lib/_speedups.cpython-38.so.1", "addon.xml"])


@pytest.mark.parametrize("name", ["a.dll", "lib/b.DLL", "c.dylib", "d.pyd", "e.so", "f.so.1", "g.so.1.2.3", "dir/h.SO.2"])
def test_native_file_names_are_binary(name):
    assert is_binary_addon(fx("plugin.video.seren"), [name])


@pytest.mark.parametrize("name", ["resources/solution.txt", "a.dll.txt", "lib/foo.so.bak", "pyd/readme.md", "x.sol", "some.dylib/readme"])
def test_other_file_names_are_not_binary(name):
    assert not is_binary_addon(fx("plugin.video.seren"), [name])


def test_platform_list_without_all_is_binary():
    assert is_binary_addon(xml_with_platform("osx64 windx"), [])


def test_platform_list_with_all_is_not_binary():
    assert not is_binary_addon(xml_with_platform("all"), [])
    assert not is_binary_addon(xml_with_platform(" linux all "), [])


def test_empty_or_missing_platform_is_not_binary():
    assert not is_binary_addon(xml_with_platform(""), [])
    assert not is_binary_addon(b'<addon id="x.y" version="1.0.0"/>', [])


@pytest.mark.parametrize("attr", ["library_linux", "library_android", "library_osx", "library_x"])
def test_any_library_prefixed_attribute_is_binary(attr):
    xml = ('<addon id="x.y" version="1"><extension point="kodi.vfs" %s="x"/></addon>' % attr).encode("utf-8")
    assert is_binary_addon(xml, [])


@pytest.mark.parametrize("library", ["x.dll", "x.so", "x.dylib", "x.pyd", "X.DLL"])
def test_native_library_attribute_is_binary(library):
    xml = ('<addon id="x.y" version="1"><extension point="xbmc.python.script" library="%s"/></addon>' % library).encode("utf-8")
    assert is_binary_addon(xml, [])


def test_python_library_attribute_is_not_binary():
    xml = b'<addon id="x.y" version="1"><extension point="xbmc.python.script" library="main.py"/></addon>'
    assert not is_binary_addon(xml, [])


def test_repository_detection():
    assert is_repository_addon(fx("repository.vagval")) and not is_repository_addon(fx("plugin.video.seren"))
    assert not is_repository_addon(fx("skin.estuary"))


@pytest.mark.parametrize(
    "sid",
    [
        "audiooutput.passthroughdevice",
        "audiooutput.audiodevice",
        "audiooutput.channels",
        "videoscreen.resolution",
        "videoplayer.adjustrefreshrate",
        "input.enablemouse",
        "services.devicename",
        "powermanagement.displaysoff",
        "services.webserverpassword",
        "services.webserver",
        "services.webserverusername",
        "services.esallinterfaces",
        "services.zeroconf",
        "services.airplay",
        "services.upnpserver",
        "network.httpproxyusername",
        "network.httpproxyserver",
        # every audio output setting is the device's own
        "audiooutput.volumesteps",
        "audiooutput.config",
        "audiooutput.samplerate",
        "audiooutput.dtshdpassthrough",
        # the video player's hardware decoders and scalers
        "videoplayer.usemediacodec",
        "videoplayer.usemediacodecsurface",
        "videoplayer.usevaapi",
        "videoplayer.usedxva2",
        "videoplayer.usevideotoolbox",
        "videoplayer.usedisplayasclock",
        "videoplayer.hqscalers",
        # the owner's local folders
        "pictures.screenshotpath",
        "subtitles.custompath",
        "audiocds.recordingpath",
        "debug.screenshotpath",
        "pvrparental.enabled",
        "pvrparental.pin",
        "pvrparental.duration",
        "smb.workgroup",
        "smb.winsserver",
        "smb.minprotocol",
        # the device's own identity and window size
        "services.deviceuuid",
        "window.width",
        "window.height",
        # a security switch: installing from zip files
        "addons.unknownsources",
    ],
)
def test_excluded_settings(sid):
    assert is_excluded_setting(sid)


@pytest.mark.parametrize("sid", [
    "lookandfeel.skin", "locale.country", "subtitles.languages", "locale.language", "videoplayer.seekdelay",
    "videoplayer.stretch43", "subtitles.height", "videolibrary.showunwatchedplots", "pictures.usetags",
])  # fmt: skip
def test_kept_settings(sid):
    assert not is_excluded_setting(sid)


def test_setting_pattern_constants():
    assert "videoscreen.*" in DEVICE_SETTING_PATTERNS and "*password*" in PRIVATE_SETTING_PATTERNS
    assert {"pvrparental.*", "smb.*"} <= set(PRIVATE_SETTING_PATTERNS)
    assert {"audiooutput.*", "videoplayer.use*", "videoplayer.hqscalers", "*path"} <= set(DEVICE_SETTING_PATTERNS)
    assert {"audiooutput.audiodevice", "audiooutput.passthrough*", "videoplayer.adjustrefreshrate"} <= set(
        DEVICE_SETTING_PATTERNS
    )  # the older entries stay
    assert {"services.deviceuuid", "window.*"} <= set(DEVICE_SETTING_PATTERNS)
    assert "addons.unknownsources" in PRIVATE_SETTING_PATTERNS



def test_is_device_setting_is_the_device_list_only():
    assert all(is_device_setting(s) for s in ("audiooutput.audiodevice", "videoscreen.resolution", "subtitles.custompath"))
    # a FULL reset keeps the device's own identity and window size
    assert all(is_device_setting(s) for s in ("services.deviceuuid", "window.width", "window.height"))
    # private, so a FULL reset clears them
    assert not any(is_device_setting(s) for s in ("services.webserver", "locale.language", "smb.workgroup",
                                                  "pvrparental.pin", "addons.unknownsources"))

@pytest.mark.parametrize(
    "name",
    [
        "../x", "/abs", "C:/x", "a\\b", "addons/../../x", "", "a/\x00b", "x/..",
        # an empty or "." segment: extractors normalise these away, so the checked name is not the written one
        "a//b", "addons//x/y", "addons/./x/y", "./a", "a/.", ".", "a//", "//",
    ],
)
def test_unsafe_members(name):
    assert not is_safe_member(name)


@pytest.mark.parametrize(
    "name",
    ["build.json", "addons/plugin.video.seren/seren.py", "userdata/addon_data/x/a..b", "addons/x/", "userdata/", "a/.b/c"],
)
def test_safe_members(name):
    assert is_safe_member(name)


def test_backup_paths():
    assert backup_path_violation("userdata/Database/MyVideos131.db") is None
    assert backup_path_violation("userdata/Database/Textures13.db") and backup_path_violation("userdata/Thumbnails/0/a.jpg")


def test_backup_keeps_guisettings_profiles_and_peripheral_data():
    # R8: a backup is a same-device rollback, so guisettings/profiles/peripheral_data stay in it
    for name in ("userdata/guisettings.xml", "userdata/profiles.xml", "userdata/peripheral_data/x.xml"):
        assert backup_path_violation(name) is None


def test_backup_never_carries_live_addons_db():
    assert backup_path_violation("userdata/Database/Addons33.db")
    assert backup_path_violation("userdata/database/ADDONS7.DB")
    assert backup_path_violation("userdata/Database/Addons33.db-wal")


@pytest.mark.parametrize(
    "name",
    [
        "userdata/Database/MyMusic82.db",
        "userdata/Database/ViewModes6.db",
        "userdata/Database/AddonsBackup.db",
        "userdata/addon_data/plugin.video.fenlight/databases/maincache.db",
        "userdata/addon_data/x/settings.xml",
        "userdata/RssFeeds.xml",
        "userdata/favourites.xml",
        "userdata/guisettings.xml",
        "userdata/profiles.xml",
        "userdata/peripheral_data/x.xml",
        "addons/plugin.video.seren/seren.py",
    ],
)
def test_backup_accepts(name):
    assert backup_path_violation(name) is None


@pytest.mark.parametrize(
    "name",
    [
        "userdata/Thumbnails/Video/0/a.tbn",
        "addons/packages/x.zip",
        "addons/temp/x",
        "userdata/addon_data/x/debug.log",
        "../x",
        "/abs",
        "a\\b",
        "userdata/addon_data/../Database/x",
        "C:/x",
        "userdata/Thumbnails/0/a.jpg",
        "addons/Packages/x.zip",
    ],
)
def test_backup_rejects(name):
    assert backup_path_violation(name)


@pytest.mark.parametrize(
    "name",
    [
        "userdata/addon_data/a.b/x.sqlite-wal",
        "userdata/addon_data/a.b/y.sqlite3-shm",
        "userdata/addon_data/a.b/z.sqlite-journal",
        "userdata/addon_data/a.b/w.db-wal",
        "userdata/addon_data/a.b/V.SQLITE3",
    ],
)
def test_addon_databases_include_their_sidecars(name):
    assert is_addon_database(name)


@pytest.mark.parametrize(
    "name", ["userdata/addon_data/a.b/x.sqlite-bak", "userdata/addon_data/a.b/x.json", "userdata/Database/x.db"]
)
def test_not_addon_databases(name):
    assert not is_addon_database(name)
