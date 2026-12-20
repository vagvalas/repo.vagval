"""The Kodi adapters (vagval/kodi/env.py) against the fake xbmc modules in tests/fakes."""

import collections
import os
import shutil
import sys
import types

import pytest
import xbmc

from vagval.core.firstrun import FULL_RESET_NAME, WIZARD_TITLE, KodiOps
from vagval.core.fs import FS
from vagval.core.presetrun import PresetOps
from vagval.kodi import env
from vagval.kodi.env import KodiFS, KodiPlatformOps, detect_platform

CONFIRM = "SendClick(yesnodialog,11)"


# ---- platform and environment ----------------------------------------------------------------------


def test_platform_order(fake_conditions):
    fake_conditions({"System.Platform.TVOS", "System.Platform.Darwin", "System.Platform.OSX"})
    assert detect_platform() == "tvos"


def test_android_beats_linux(fake_conditions):
    fake_conditions({"System.Platform.Android", "System.Platform.Linux"})
    assert detect_platform() == "android"


@pytest.mark.parametrize(
    "conditions, expected",
    [
        (["System.Platform.IOS", "System.Platform.Darwin"], "ios"),
        (["System.Platform.IOS", "System.Platform.OSX"], "ios"),
        (["System.Platform.OSX", "System.Platform.Darwin"], "osx"),
        (["System.Platform.Linux"], "linux"),
        (["System.Platform.Windows"], "windows"),
        (["System.Platform.UWP", "System.Platform.Windows"], "windows"),
        (["System.Platform.UWP"], "windows"),
        ([], "linux"),
    ],
)
def test_platform_table(fake_conditions, conditions, expected):
    fake_conditions(set(conditions))
    assert detect_platform() == expected


def test_platform_is_asked_in_order_and_stops_at_the_first_hit(fake_conditions, fakes):
    fake_conditions({"System.Platform.Android"})
    detect_platform()
    assert fakes.cond_log == [
        "System.Platform.TVOS",
        "System.Platform.IOS",
        "System.Platform.OSX",
        "System.Platform.Android",
    ]


def test_kodi_version(fakes):
    fakes.addon_info["xbmc.addon"]["version"] = "21.0.1"
    assert env.kodi_version() == "21.0.1"


def test_paths_are_translated(fakes):
    assert env.home_path() == fakes.home + os.sep
    assert env.temp_path() == fakes.temp + os.sep
    assert env.log_path() == os.path.join(fakes.logpath, "kodi.log")


def test_free_bytes_is_disk_usage_free(monkeypatch, tmp_path):
    usage = collections.namedtuple("usage", "total used free")
    seen = []
    monkeypatch.setattr(shutil, "disk_usage", lambda path: seen.append(path) or usage(10, 4, 6))
    assert env.free_bytes(str(tmp_path)) == 6
    assert seen == [str(tmp_path)]


def test_free_bytes_of_a_real_folder(tmp_path):
    assert env.free_bytes(str(tmp_path)) > 0


def test_certifi_path(monkeypatch):
    monkeypatch.setitem(sys.modules, "certifi", types.SimpleNamespace(where=lambda: "/ca/cacert.pem"))
    assert env.certifi_path() == "/ca/cacert.pem"


def test_certifi_path_without_the_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "certifi", None)  # makes "import certifi" raise ImportError
    assert env.certifi_path() is None


def test_make_kodi_opener_passes_the_certifi_bundle(monkeypatch):
    seen = []
    monkeypatch.setattr(env, "certifi_path", lambda: "/ca/cacert.pem")
    monkeypatch.setattr(env, "make_opener", lambda cafile: seen.append(cafile) or "the opener")
    assert env.make_kodi_opener() == "the opener"
    assert seen == ["/ca/cacert.pem"]


def test_make_kodi_opener_passes_a_timeout_on(monkeypatch):
    seen = []
    monkeypatch.setattr(env, "certifi_path", lambda: "/ca/cacert.pem")
    monkeypatch.setattr(env, "make_opener", lambda cafile, timeout=30.0: seen.append((cafile, timeout)) or "opener")
    assert env.make_kodi_opener(timeout=5) == "opener"
    assert seen == [("/ca/cacert.pem", 5)]


def test_force_close_is_exit_1(monkeypatch):
    codes = []
    monkeypatch.setattr(os, "_exit", codes.append)
    env.force_close()
    assert codes == [1]


# ---- KodiFS ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path, as_folder, child, parent",
    [
        ("/home/u/.kodi/userdata", "/home/u/.kodi/userdata/", "/home/u/.kodi/userdata/x.xml", "/home/u/.kodi"),
        ("/home/u/.kodi/userdata/", "/home/u/.kodi/userdata/", "/home/u/.kodi/userdata/x.xml", "/home/u/.kodi"),
        ("C:\\Kodi\\userdata", "C:\\Kodi\\userdata\\", "C:\\Kodi\\userdata\\x.xml", "C:\\Kodi"),
        ("special://home/userdata", "special://home/userdata/", "special://home/userdata/x.xml", "special://home"),
        ("x.xml", "x.xml/", "x.xml/x.xml", ""),
    ],
)
def test_path_helpers(path, as_folder, child, parent):
    assert env._dir_form(path) == as_folder
    assert env._child(path, "x.xml") == child
    assert env._parent(path) == parent


def test_kodifs_is_an_fs():
    assert isinstance(KodiFS(), FS)


def test_kodifs_round_trip(tmp_path, fakes):
    fs = KodiFS()
    p = str(tmp_path / "userdata" / "favourites.xml")
    fs.write_bytes(p, b"<f/>")
    assert fs.read_bytes(p) == b"<f/>" and fakes.vfs_writes == [p]


def test_write_bytes_creates_the_parent_folders(tmp_path):
    fs = KodiFS()
    p = str(tmp_path / "a" / "b" / "c.bin")
    fs.write_bytes(p, b"\x00\x01\xff")
    assert (tmp_path / "a" / "b" / "c.bin").read_bytes() == b"\x00\x01\xff"


def test_write_bytes_replaces_a_longer_file(tmp_path):
    fs = KodiFS()
    p = str(tmp_path / "x.txt")
    fs.write_bytes(p, b"a long first version")
    fs.write_bytes(p, b"short")
    assert fs.read_bytes(p) == b"short"


def test_write_bytes_empty_file(tmp_path):
    fs = KodiFS()
    p = str(tmp_path / "empty")
    fs.write_bytes(p, b"")
    assert fs.read_bytes(p) == b"" and fs.exists(p) and fs.size(p) == 0


def test_write_bytes_raises_when_the_write_is_refused(tmp_path, fakes):
    fakes.write_ok = False
    with pytest.raises(OSError):
        KodiFS().write_bytes(str(tmp_path / "x.xml"), b"<x/>")


def test_write_bytes_raises_when_less_than_all_was_stored(tmp_path, fakes):
    fakes.short_write = True
    with pytest.raises(OSError):
        KodiFS().write_bytes(str(tmp_path / "x.xml"), b"<settings></settings>")


class ZeroStat:
    """xbmcvfs.Stat as tvOS answers it for an NSUserDefaults-backed userdata/*.xml: size 0 whatever is in it."""

    def __init__(self, path):
        pass

    def st_size(self):
        return 0

    def st_mtime(self):
        return 0


def test_write_bytes_checks_the_content_when_stat_says_no_size(tmp_path, monkeypatch):
    monkeypatch.setattr(env.xbmcvfs, "Stat", ZeroStat)
    p = str(tmp_path / "guisettings.xml")
    KodiFS().write_bytes(p, b"<settings version=\"2\" />")
    assert (tmp_path / "guisettings.xml").read_bytes() == b"<settings version=\"2\" />"


def test_write_bytes_raises_when_stat_and_the_content_both_disagree(tmp_path, fakes, monkeypatch):
    monkeypatch.setattr(env.xbmcvfs, "Stat", ZeroStat)
    fakes.short_write = True
    with pytest.raises(OSError, match="wrote 0 of 21 bytes"):
        KodiFS().write_bytes(str(tmp_path / "x.xml"), b"<settings></settings>")


def test_write_bytes_raises_when_stat_disagrees_and_the_file_cannot_be_read_back(tmp_path, monkeypatch):
    monkeypatch.setattr(env.xbmcvfs, "Stat", ZeroStat)

    def unreadable(self, p):
        raise OSError("cannot read %s" % p)

    monkeypatch.setattr(KodiFS, "read_bytes", unreadable)
    with pytest.raises(OSError, match="wrote 0 of 4 bytes"):
        KodiFS().write_bytes(str(tmp_path / "x.xml"), b"<x/>")


def test_write_bytes_raises_when_the_parent_cannot_be_created(tmp_path, fakes):
    fakes.mkdirs_ok = False
    with pytest.raises(OSError):
        KodiFS().write_bytes(str(tmp_path / "missing" / "x.xml"), b"<x/>")
    assert fakes.vfs_writes == []


def test_write_bytes_raises_when_the_parent_is_a_file(tmp_path):
    (tmp_path / "blocker").write_bytes(b"i am a file")
    with pytest.raises(OSError):
        KodiFS().write_bytes(str(tmp_path / "blocker" / "x.xml"), b"<x/>")


def test_write_bytes_of_nothing_never_calls_file_write(tmp_path, fakes):
    # R32: an empty write is only an open and a close; xbmcvfs.File.write may answer False for zero bytes.
    fakes.write_ok = False  # any File.write would fail
    p = str(tmp_path / "empty.json")
    KodiFS().write_bytes(p, b"")
    assert fakes.vfs_writes == [] and os.path.getsize(p) == 0


def test_write_bytes_of_nothing_empties_a_file(tmp_path, fakes):
    p = str(tmp_path / "favourites.xml")
    KodiFS().write_bytes(p, b"<favourites>a lot</favourites>")
    KodiFS().write_bytes(p, b"")
    assert os.path.getsize(p) == 0 and fakes.vfs_writes == [p]


def test_write_bytes_of_nothing_raises_when_no_file_was_made(tmp_path):
    folder = tmp_path / "a_folder"
    folder.mkdir()
    with pytest.raises(OSError):
        KodiFS().write_bytes(str(folder), b"")


def test_read_bytes_of_a_missing_file_raises(tmp_path):
    with pytest.raises(OSError):
        KodiFS().read_bytes(str(tmp_path / "nope.xml"))


def test_read_bytes_of_a_folder_raises(tmp_path):
    with pytest.raises(OSError):
        KodiFS().read_bytes(str(tmp_path))


def test_read_bytes_raises_on_a_short_read(tmp_path, fakes):
    p = str(tmp_path / "x.xml")
    KodiFS().write_bytes(p, b"<settings></settings>")
    fakes.short_read = True
    with pytest.raises(OSError):
        KodiFS().read_bytes(p)


def test_iter_chunks_reads_through_xbmcvfs_in_pieces(tmp_path, fakes, monkeypatch):
    p = str(tmp_path / "big.bin")
    data = bytes(range(256)) * 41  # 10496 bytes
    (tmp_path / "big.bin").write_bytes(data)
    asked = []
    real_read = env.xbmcvfs.File.readBytes

    def spy(handle, numBytes=0):
        asked.append(numBytes)
        return real_read(handle, numBytes)

    monkeypatch.setattr(env.xbmcvfs.File, "readBytes", spy)
    chunks = list(KodiFS().iter_chunks(p, 4096))
    assert [len(c) for c in chunks] == [4096, 4096, 2304] and b"".join(chunks) == data
    assert asked == [4096] * 4  # until it comes back empty


def test_iter_chunks_of_an_empty_file(tmp_path):
    (tmp_path / "empty.bin").write_bytes(b"")
    assert list(KodiFS().iter_chunks(str(tmp_path / "empty.bin"))) == []


def test_iter_chunks_of_a_missing_file_or_a_folder_raises(tmp_path):
    with pytest.raises(OSError):
        list(KodiFS().iter_chunks(str(tmp_path / "nope.bin")))
    with pytest.raises(OSError):
        list(KodiFS().iter_chunks(str(tmp_path)))


def test_iter_chunks_raises_on_a_short_read(tmp_path, fakes):
    (tmp_path / "x.bin").write_bytes(b"0123456789" * 10)
    fakes.short_read = True
    with pytest.raises(OSError):
        list(KodiFS().iter_chunks(str(tmp_path / "x.bin"), 1 << 20))


def test_read_bytes_does_not_copy_what_xbmcvfs_returned(tmp_path):
    (tmp_path / "x.xml").write_bytes(b"<x/>")
    data = KodiFS().read_bytes(str(tmp_path / "x.xml"))
    assert data == b"<x/>" and isinstance(data, bytearray)  # File.readBytes' own buffer, no bytes() copy


def test_exists_and_isdir(tmp_path):
    fs = KodiFS()
    (tmp_path / "folder").mkdir()
    (tmp_path / "file.txt").write_bytes(b"x")
    assert fs.exists(str(tmp_path / "folder")) and fs.isdir(str(tmp_path / "folder"))
    assert fs.exists(str(tmp_path / "file.txt")) and not fs.isdir(str(tmp_path / "file.txt"))
    assert not fs.exists(str(tmp_path / "nope")) and not fs.isdir(str(tmp_path / "nope"))
    assert fs.isdir(str(tmp_path / "folder") + "/")  # already with a separator
    assert not fs.exists("") and not fs.isdir("")


def test_special_paths_go_through_xbmcvfs(fakes):
    fs = KodiFS()
    fs.write_bytes("special://home/userdata/favourites.xml", b"<f/>")
    assert fs.read_bytes("special://home/userdata/favourites.xml") == b"<f/>"
    assert fs.isdir("special://home/userdata") and fs.exists("special://home/userdata/favourites.xml")
    assert os.path.isfile(os.path.join(fakes.home, "userdata", "favourites.xml"))


def test_listdir_is_sorted_and_split(tmp_path):
    fs = KodiFS()
    for name in ("b", "a", "c"):
        (tmp_path / name).mkdir()
    for name in ("z.txt", "m.txt", "a.txt"):
        (tmp_path / name).write_bytes(b"x")
    assert fs.listdir(str(tmp_path)) == (["a", "b", "c"], ["a.txt", "m.txt", "z.txt"])
    assert fs.listdir(str(tmp_path) + "/") == (["a", "b", "c"], ["a.txt", "m.txt", "z.txt"])


def test_listdir_of_a_missing_path_or_a_file_is_empty(tmp_path):
    fs = KodiFS()
    (tmp_path / "file.txt").write_bytes(b"x")
    assert fs.listdir(str(tmp_path / "nope")) == ([], [])
    assert fs.listdir(str(tmp_path / "file.txt")) == ([], [])


def test_walk_files_is_sorted_relative_posix(tmp_path):
    fs = KodiFS()
    for rel in ("z.txt", "sub/b.txt", "sub/deeper/c.txt", "a.txt"):
        fs.write_bytes(str(tmp_path / rel), b"x")
    assert fs.walk_files(str(tmp_path)) == ["a.txt", "sub/b.txt", "sub/deeper/c.txt", "z.txt"]


def test_copy_writes_through_xbmcvfs(tmp_path, fakes):
    fs = KodiFS()
    src, dst = str(tmp_path / "in.xml"), str(tmp_path / "out" / "copy.xml")
    fs.write_bytes(src, b"<c/>")
    fakes.vfs_writes.clear()
    fs.copy(src, dst)
    assert fs.read_bytes(dst) == b"<c/>" and fakes.vfs_writes == [dst]


def test_size(tmp_path):
    fs = KodiFS()
    fs.write_bytes(str(tmp_path / "f.bin"), b"12345")
    assert fs.size(str(tmp_path / "f.bin")) == 5
    assert fs.size(str(tmp_path / "nope")) == 0
    assert fs.size(str(tmp_path)) == 0  # a folder has no size


def test_delete_a_file(tmp_path):
    fs = KodiFS()
    p = str(tmp_path / "f.txt")
    fs.write_bytes(p, b"x")
    assert fs.delete(p) is True
    assert not fs.exists(p)


def test_delete_a_missing_path_is_true(tmp_path):
    assert KodiFS().delete(str(tmp_path / "never-there")) is True


def test_delete_a_folder_is_false_and_leaves_it(tmp_path):
    (tmp_path / "folder").mkdir()
    assert KodiFS().delete(str(tmp_path / "folder")) is False
    assert (tmp_path / "folder").is_dir()


def test_delete_that_fails_is_false(tmp_path, fakes):
    p = tmp_path / "locked.txt"
    p.write_bytes(b"x")
    fakes.undeletable.add(str(p))
    assert KodiFS().delete(str(p)) is False
    assert p.exists()


def test_makedirs_creates_nested_and_is_idempotent(tmp_path):
    fs = KodiFS()
    p = str(tmp_path / "a" / "b" / "c")
    fs.makedirs(p)
    fs.makedirs(p)
    assert (tmp_path / "a" / "b" / "c").is_dir()


def test_makedirs_raises_when_the_folder_is_not_there_afterwards(tmp_path, fakes):
    fakes.mkdirs_ok = False
    with pytest.raises(OSError):
        KodiFS().makedirs(str(tmp_path / "new"))


def test_makedirs_raises_on_a_file(tmp_path):
    (tmp_path / "f").write_bytes(b"x")
    with pytest.raises(OSError):
        KodiFS().makedirs(str(tmp_path / "f"))


def test_makedirs_of_an_existing_folder_needs_no_mkdirs(tmp_path, fakes):
    fakes.mkdirs_ok = False
    KodiFS().makedirs(str(tmp_path))  # already there: fine, even though mkdirs would refuse


def _tree(root):
    for rel in ("a.txt", "sub/b.txt", "sub/deeper/c.txt", "empty/.keep"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    return root


def test_rmtree_removes_everything_and_reports_nothing(tmp_path, fakes):
    tree = _tree(tmp_path / "tree")
    assert KodiFS().rmtree(str(tree)) == []
    assert not tree.exists()
    assert any(force for _, force in fakes.rmdirs)  # the folders themselves go with rmdir(force=True)


def test_rmtree_of_a_missing_path_is_nothing_to_do(tmp_path):
    assert KodiFS().rmtree(str(tmp_path / "never-there")) == []


def test_rmtree_of_a_file_removes_it(tmp_path):
    p = tmp_path / "f.txt"
    p.write_bytes(b"x")
    assert KodiFS().rmtree(str(p)) == []
    assert not p.exists()


def test_rmtree_returns_what_it_could_not_remove(tmp_path, fakes):
    tree = _tree(tmp_path / "tree")
    stuck = tree / "sub" / "deeper" / "c.txt"
    fakes.undeletable.add(str(stuck))
    assert KodiFS().rmtree(str(tree)) == [str(stuck)]
    assert stuck.exists()  # its folders stay, the rest is gone
    assert not (tree / "a.txt").exists() and not (tree / "sub" / "b.txt").exists() and not (tree / "empty").exists()


def test_rmtree_reports_a_folder_that_will_not_go(tmp_path, fakes):
    tree = _tree(tmp_path / "tree")
    fakes.rmdir_ok = False
    assert KodiFS().rmtree(str(tree)) == [str(tree / "empty"), str(tree / "sub" / "deeper")]
    assert tree.exists()


def _symlink(target, link):
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")


def test_rmtree_never_follows_a_symlinked_folder(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_bytes(b"keep me")
    tree = _tree(tmp_path / "tree")
    _symlink(outside, tree / "link")
    assert KodiFS().rmtree(str(tree)) == []
    assert not tree.exists()
    assert (outside / "precious.txt").read_bytes() == b"keep me"


def test_rmtree_of_a_symlink_removes_only_the_link(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_bytes(b"keep me")
    link = tmp_path / "link"
    _symlink(outside, link)
    assert KodiFS().rmtree(str(link)) == []
    assert not os.path.lexists(str(link))
    assert (outside / "precious.txt").read_bytes() == b"keep me"


# ---- KodiPlatformOps: installing addons --------------------------------------------------------------


def test_ops_is_a_kodiops(fake_conditions):
    assert isinstance(KodiPlatformOps(), KodiOps)


def test_ops_platform_is_detected(fake_conditions):
    fake_conditions({"System.Platform.Android", "System.Platform.Linux"})
    assert KodiPlatformOps().platform == "android"


def test_has_addon_asks_json_rpc(fakes):
    fakes.installed["inputstream.adaptive"] = True
    assert KodiPlatformOps().has_addon("inputstream.adaptive") is True
    assert fakes.jsonrpc[-1]["method"] == "Addons.GetAddonDetails"
    assert fakes.jsonrpc[-1]["params"] == {"addonid": "inputstream.adaptive", "properties": ["enabled"]}
    assert not any("HasAddon" in condition for condition in fakes.cond_log)


def test_has_addon_counts_a_disabled_addon_as_present(fakes):
    fakes.installed["inputstream.adaptive"] = False  # installed, switched off
    assert KodiPlatformOps().has_addon("inputstream.adaptive") is True


def test_has_addon_is_false_for_an_addon_kodi_does_not_know(fakes):
    assert KodiPlatformOps().has_addon("not.installed") is False  # the fake answers with an error


def test_has_addon_is_false_on_a_reply_that_is_not_json(fakes):
    fakes.jsonrpc_replies["Addons.GetAddonDetails"] = "<html>not json</html>"
    assert KodiPlatformOps().has_addon("x.y") is False


@pytest.fixture(autouse=True)
def fresh_warning_memory(monkeypatch):
    """_rpc logs a repeated warning once; a test must not inherit what the previous test logged last."""
    monkeypatch.setattr(env, "_last_warning", [""])


def warnings_logged(fakes):
    return [message for level, message in fakes.log_records if level == xbmc.LOGWARNING]


def test_a_reply_that_is_not_json_is_logged_as_a_warning(fakes):
    fakes.jsonrpc_replies["Addons.SetAddonEnabled"] = "<html>not json</html>"
    KodiPlatformOps().set_enabled("x.y", True)
    (warning,) = warnings_logged(fakes)
    assert "Addons.SetAddonEnabled" in warning and "<html>not json</html>" in warning


def test_an_error_reply_is_logged_as_a_warning(fakes):
    KodiPlatformOps().set_enabled("not.installed", True)
    (warning,) = warnings_logged(fakes)
    assert "Addons.SetAddonEnabled" in warning and "not.installed" in warning and "Invalid params." in warning


def test_an_accepted_reply_is_not_logged(fakes):
    fakes.installed["x.y"] = False
    KodiPlatformOps().set_enabled("x.y", True)
    assert warnings_logged(fakes) == []


def test_the_same_error_again_and_again_is_logged_once(fakes):
    # install_addon polls has_addon every 0.5 s; a missing addon answers with the same error each time
    ops = KodiPlatformOps()
    for _ in range(5):
        ops.has_addon("inputstream.adaptive")
    ops.set_enabled("not.installed", True)
    ops.has_addon("inputstream.adaptive")
    warnings = warnings_logged(fakes)
    assert len(warnings) == 3
    assert ["GetAddonDetails" in w for w in warnings] == [True, False, True]


def test_install_addon_confirms_dialog(fakes):
    fakes.after_builtin("InstallAddon(inputstream.adaptive)", show="yesnodialog", then_has_addon=True)
    assert KodiPlatformOps().install_addon("inputstream.adaptive", 5)
    assert "SendClick(yesnodialog,11)" in fakes.builtins
    assert fakes.builtins[0] == "InstallAddon(inputstream.adaptive)"


def test_install_addon_without_a_dialog(fakes):
    fakes.after_builtin("InstallAddon(x.y)", then_has_addon=True, after=1.2)
    assert KodiPlatformOps().install_addon("x.y", 30)
    assert fakes.builtins == ["InstallAddon(x.y)"]
    assert sum(fakes.waits) < 2  # returns as soon as it is there, not after the timeout


def test_install_addon_confirms_a_dialog_that_comes_up_late(fakes):
    fakes.after_builtin("InstallAddon(x.y)", show="yesnodialog", show_after=4.0, then_has_addon=True)
    assert KodiPlatformOps().install_addon("x.y", 30)
    assert fakes.builtins.count(CONFIRM) == 1


def test_install_addon_leaves_a_dialog_that_comes_up_after_ten_seconds(fakes):
    fakes.after_builtin("InstallAddon(x.y)", show="yesnodialog", show_after=12.0, then_has_addon=True)
    assert not KodiPlatformOps().install_addon("x.y", 20)
    assert CONFIRM not in fakes.builtins


def test_install_addon_gives_up_at_the_timeout_without_really_sleeping(fakes):
    assert not KodiPlatformOps().install_addon("x.y", 5)
    assert fakes.builtins == ["InstallAddon(x.y)"]
    assert set(fakes.waits) == {0.5} and sum(fakes.waits) == 5  # polls every 500 ms


def test_install_addon_stops_when_kodi_shuts_down(fakes):
    fakes.abort_after_waits = 3
    assert not KodiPlatformOps().install_addon("x.y", 120)
    assert len(fakes.waits) == 3


def test_install_addon_does_not_start_when_kodi_is_shutting_down(fakes):
    fakes.abort_requested = True
    assert not KodiPlatformOps().install_addon("x.y", 120)
    assert fakes.builtins == [] and fakes.waits == []


def test_install_addon_already_installed_is_done(fakes):
    fakes.installed["x.y"] = True
    assert KodiPlatformOps().install_addon("x.y", 120)
    assert fakes.builtins == []


def test_install_addon_installed_but_disabled_is_present_and_sends_no_builtin(fakes):
    fakes.installed["x.y"] = False
    assert KodiPlatformOps().install_addon("x.y", 120)
    assert fakes.builtins == [] and fakes.waits == []


def test_install_addon_polls_with_json_rpc_until_kodi_reports_the_addon(fakes):
    fakes.after_builtin("InstallAddon(x.y)", then_has_addon=True, after=1.2)
    assert KodiPlatformOps().install_addon("x.y", 30)
    polls = [call for call in fakes.jsonrpc if call["method"] == "Addons.GetAddonDetails"]
    assert len(polls) == len(fakes.jsonrpc) >= 4  # the pre-check, then once per 500 ms until it shows up
    assert all(call["params"]["addonid"] == "x.y" for call in polls)
    assert not any("HasAddon" in condition for condition in fakes.cond_log)


def getaddons_calls(fakes):
    return [call["params"] for call in fakes.jsonrpc if call["method"] == "Addons.GetAddons"]


def test_installable_ids_are_what_kodi_has_installed_and_can_install(fakes):
    fakes.installed["plugin.video.seren"] = True
    fakes.repo_addons = {"plugin.video.Umbrella"}
    assert KodiPlatformOps().installable_ids() == {"plugin.video.seren", "plugin.video.umbrella"}
    assert getaddons_calls(fakes) == [{"installed": "all", "properties": ["installed"]}]


def test_installable_ids_ask_for_the_addons_not_installed_where_all_is_refused(fakes):
    fakes.installed["plugin.video.seren"] = True
    fakes.repo_addons = {"plugin.video.umbrella"}
    fakes.getaddons_all = False
    assert KodiPlatformOps().installable_ids() == {"plugin.video.umbrella"}
    assert getaddons_calls(fakes) == [{"installed": "all", "properties": ["installed"]}, {"installed": False}]


@pytest.mark.parametrize("reply", [None, "not json", {"result": {"limits": {"total": 0}}}, {"result": "OK"}])
def test_installable_ids_are_none_when_kodi_gives_no_usable_answer(fakes, reply):
    if reply is not None:  # None: the fake answers an error ("Method not found")
        fakes.jsonrpc_replies["Addons.GetAddons"] = reply
    assert KodiPlatformOps().installable_ids() is None
    assert len(getaddons_calls(fakes)) == 2


# ---- KodiPlatformOps: enabling, repositories, skin, dialogs -------------------------------------------


def test_set_enabled_payload(fakes):
    fakes.installed["plugin.video.seren"] = False
    ops = KodiPlatformOps()
    assert ops.set_enabled("plugin.video.seren", True) is True
    assert fakes.jsonrpc[-1]["method"] == "Addons.SetAddonEnabled"
    assert fakes.jsonrpc[-1]["params"] == {"addonid": "plugin.video.seren", "enabled": True}
    assert fakes.installed["plugin.video.seren"] is True
    assert ops.set_enabled("plugin.video.seren", False) is True
    assert fakes.jsonrpc[-1]["params"] == {"addonid": "plugin.video.seren", "enabled": False}


def test_set_enabled_is_false_when_kodi_refuses(fakes):
    assert KodiPlatformOps().set_enabled("not.installed", True) is False  # the fake answers with an error


def test_set_enabled_is_false_on_a_reply_that_is_not_json(fakes):
    fakes.jsonrpc_replies["Addons.SetAddonEnabled"] = "<html>not json</html>"
    assert KodiPlatformOps().set_enabled("x.y", True) is False


def test_is_enabled_payload_and_answer(fakes):
    fakes.installed["x.y"] = True
    ops = KodiPlatformOps()
    assert ops.is_enabled("x.y") is True
    assert fakes.jsonrpc[-1]["method"] == "Addons.GetAddonDetails"
    assert fakes.jsonrpc[-1]["params"] == {"addonid": "x.y", "properties": ["enabled"]}
    fakes.installed["x.y"] = False
    assert ops.is_enabled("x.y") is False


def test_is_enabled_is_false_for_an_addon_that_is_not_installed(fakes):
    assert KodiPlatformOps().is_enabled("not.installed") is False


def test_refresh_repos(fakes):
    KodiPlatformOps().refresh_repos()
    assert fakes.builtins == ["UpdateAddonRepos", "UpdateLocalAddons"]


def test_current_skin(fakes):
    fakes.skin = "skin.arctic.horizon"
    assert KodiPlatformOps().current_skin() == "skin.arctic.horizon"


def test_set_skin_changes_the_setting_and_confirms_the_dialog(fakes):
    assert KodiPlatformOps().set_skin("skin.arctic.horizon") is True
    assert fakes.jsonrpc[-1]["method"] == "Settings.SetSettingValue"
    assert fakes.jsonrpc[-1]["params"] == {"setting": "lookandfeel.skin", "value": "skin.arctic.horizon"}
    assert CONFIRM in fakes.builtins
    assert fakes.skin == "skin.arctic.horizon"


def test_set_skin_already_in_use_changes_nothing(fakes):
    fakes.skin = "skin.estuary"
    assert KodiPlatformOps().set_skin("skin.estuary") is True
    assert fakes.jsonrpc == [] and fakes.builtins == []


def test_set_skin_is_false_when_the_setting_is_refused(fakes):
    fakes.jsonrpc_replies["Settings.SetSettingValue"] = {"error": {"code": -32602, "message": "Invalid params."}}
    assert KodiPlatformOps().set_skin("skin.nope") is False
    assert CONFIRM not in fakes.builtins


def test_set_skin_without_a_dialog_checks_the_skin_after_ten_seconds(fakes):
    fakes.skin_confirm = False
    assert KodiPlatformOps().set_skin("skin.arctic.horizon") is True
    assert CONFIRM not in fakes.builtins
    assert sum(fakes.waits) == 10


def test_set_skin_is_false_when_the_skin_does_not_change(fakes):
    fakes.skin_applies = False
    assert KodiPlatformOps().set_skin("skin.arctic.horizon") is False


def test_set_skin_is_false_when_kodi_goes_back_to_the_old_skin(fakes):
    fakes.skin_keeps = False
    assert KodiPlatformOps().set_skin("skin.arctic.horizon") is False


def test_set_skin_stops_when_kodi_shuts_down(fakes):
    fakes.skin_confirm = False
    fakes.abort_after_waits = 2
    assert KodiPlatformOps().set_skin("skin.arctic.horizon") is False
    assert len(fakes.waits) == 2


def test_aborting_is_kodi_shutting_down(fakes):
    ops = KodiPlatformOps()
    assert ops.aborting() is False
    fakes.abort_requested = True
    assert ops.aborting() is True


def test_ask_restore(fakes, fake_conditions):
    fake_conditions({"System.Platform.Windows"})
    ops = KodiPlatformOps()
    assert ops.ask_restore("Seren Lite") is True
    fakes.yesno_answer = False
    assert ops.ask_restore("Seren Lite") is False
    ask = fakes.dialogs[0]
    assert ask["kind"] == "yesno" and ask["heading"] == WIZARD_TITLE
    assert ask["message"] == ("The install of Seren Lite didn't finish.[CR]Restore the backup made before it?[CR]"
                              "Kodi will close by itself when it finishes. Open Kodi again to finish.")  # fmt: skip


def test_ask_restore_names_an_unfinished_full_reset_as_such(fakes, fake_conditions):  # M11
    fake_conditions({"System.Platform.Windows"})
    KodiPlatformOps().ask_restore(FULL_RESET_NAME)
    assert fakes.dialogs[0]["message"].startswith("The FULL reset didn't finish.[CR]Restore the backup made before it?")


@pytest.mark.parametrize("conditions, os_release, reopen", [
    ({"System.Platform.TVOS"}, "", True),
    ({"System.Platform.Windows"}, "", True),
    ({"System.Platform.Linux"}, "ID=ubuntu\n", True),
    ({"System.Platform.Linux"}, 'NAME="LibreELEC"\nID=libreelec\n', False),
    ({"System.Platform.Linux"}, "ID=coreelec\n", False),
])  # fmt: skip
def test_ask_restore_says_to_open_kodi_again_except_where_systemd_restarts_it(fakes, fake_conditions, monkeypatch,
                                                                           conditions, os_release, reopen):  # M9
    fake_conditions(conditions)
    monkeypatch.setattr(env, "read_os_release", lambda: os_release)
    KodiPlatformOps().ask_restore("Main")
    closing = "[CR]Kodi will close by itself when it finishes."
    assert fakes.dialogs[0]["message"].endswith(closing + (" Open Kodi again to finish." if reopen else ""))


@pytest.mark.parametrize("conditions, os_release, restarts", [
    ({"System.Platform.Linux"}, "ID=libreelec\n", True),
    ({"System.Platform.Linux"}, 'ID="CoreELEC"\n', True),
    ({"System.Platform.Linux"}, "ID=debian\n", False),
    ({"System.Platform.Android", "System.Platform.Linux"}, "ID=libreelec\n", False),  # only Linux reads it
])  # fmt: skip
def test_kodi_restarts_itself_only_on_libreelec_and_coreelec(fake_conditions, monkeypatch, conditions, os_release,
                                                            restarts):
    fake_conditions(conditions)
    monkeypatch.setattr(env, "read_os_release", lambda: os_release)
    assert env.kodi_restarts_itself() is restarts


def test_show_summary_joins_lines_with_cr(fakes):
    KodiPlatformOps().show_summary("Build X v1 ready", ["first", "second", "third"])
    assert fakes.dialogs == [{"kind": "ok", "heading": "Build X v1 ready", "message": "first[CR]second[CR]third"}]


def test_show_summary_without_lines(fakes):
    KodiPlatformOps().show_summary("Done", [])
    assert fakes.dialogs[-1]["message"] == ""


# ---- presets: settings -----------------------------------------------------------------------------


def test_kodi_platform_ops_is_preset_ops():
    assert issubclass(KodiPlatformOps, PresetOps)


def test_set_kodi_setting_coerces_to_the_current_type(fakes):  # Review Focus 4
    fakes.kodi_settings = {"subtitles.languages": ["English"], "subtitles.fontsize": 28, "subtitles.overridefonts": False}
    ops = KodiPlatformOps()
    assert ops.set_kodi_setting("subtitles.languages", "Greek,English")
    assert fakes.jsonrpc[-1]["params"] == {"setting": "subtitles.languages", "value": ["Greek", "English"]}
    assert ops.set_kodi_setting("subtitles.fontsize", "44") and fakes.kodi_settings["subtitles.fontsize"] == 44
    assert ops.set_kodi_setting("subtitles.overridefonts", "true") and fakes.kodi_settings["subtitles.overridefonts"] is True


def test_set_kodi_setting_unknown_to_this_kodi_is_false(fakes):  # Review Focus 4
    assert not KodiPlatformOps().set_kodi_setting("subtitles.height", "38")
    assert [r["method"] for r in fakes.jsonrpc] == ["Settings.GetSettingValue"]


def test_set_kodi_setting_with_a_value_of_the_wrong_kind_is_false(fakes):
    fakes.kodi_settings = {"subtitles.fontsize": 28}
    assert not KodiPlatformOps().set_kodi_setting("subtitles.fontsize", "big")
    assert "Settings.SetSettingValue" not in [r["method"] for r in fakes.jsonrpc]


def test_set_kodi_setting_refused_by_kodi_is_false(fakes):
    fakes.kodi_settings = {"x.y": "a"}
    fakes.jsonrpc_replies["Settings.SetSettingValue"] = {"error": {"code": -32602, "message": "Invalid params."}}
    assert not KodiPlatformOps().set_kodi_setting("x.y", "b")


def test_set_addon_setting_goes_through_xbmcaddon_and_reads_back(fakes):
    fakes.installed["plugin.video.umbrella"] = True
    assert KodiPlatformOps().set_addon_setting("plugin.video.umbrella", "sources.timeout", "30")
    assert fakes.addon_settings[("plugin.video.umbrella", "sources.timeout")] == "30"


def test_set_addon_setting_for_an_unknown_addon_is_false(fakes):
    assert not KodiPlatformOps().set_addon_setting("plugin.video.nothere", "a", "1")


def test_set_addon_setting_that_does_not_read_back_is_false(fakes):
    fakes.installed["plugin.video.umbrella"] = True
    fakes.addon_setting_rejects.add(("plugin.video.umbrella", "x"))
    assert not KodiPlatformOps().set_addon_setting("plugin.video.umbrella", "x", "1")


@pytest.mark.parametrize("value, builtin", [
    (True, "Skin.SetBool(autoscroll)"), (False, "Skin.Reset(autoscroll)"),
    ('Ταινίες, "νέες" (2026)', 'Skin.SetString(autoscroll,"Ταινίες, \\"νέες\\" (2026)")'),
    ("a\\b", 'Skin.SetString(autoscroll,"a\\\\b")')])
def test_set_skin_setting_builtins(fakes, value, builtin):  # Review Focus 3
    KodiPlatformOps().set_skin_setting("autoscroll", value)
    assert fakes.builtins[-1] == builtin


def test_wait_is_virtual_and_reports_shutdown(fakes):
    ops = KodiPlatformOps()
    assert ops.wait(10) is False and fakes.waits == [10]
    fakes.abort_requested = True
    assert ops.wait(1) is True


# ---- the small questions the screens ask -------------------------------------------------------------


def test_lookup_host_resolves_through_socket(monkeypatch):
    seen = []
    monkeypatch.setattr(env.socket, "gethostbyname", lambda name: seen.append(name) or "1.2.3.4")
    assert env.lookup_host("a.bash.ws") is None and seen == ["a.bash.ws"]


def test_read_os_release_reads_the_file_and_is_empty_without_it(fakes, monkeypatch):
    monkeypatch.setattr(env.KodiFS, "read_bytes", lambda self, p: "ID=libreelec\n".encode() if p == "/etc/os-release" else b"")
    assert env.read_os_release() == "ID=libreelec\n"

    def missing(self, p):
        raise FileNotFoundError(p)

    monkeypatch.setattr(env.KodiFS, "read_bytes", missing)
    assert env.read_os_release() == ""


def test_ui_language_is_lower_case_and_defaults_to_english(fakes):
    fakes.language = "EL"
    assert env.ui_language() == "el"
    fakes.language = ""
    assert env.ui_language() == "en"


def test_set_kodi_setting_kodi_answering_false_is_false(fakes):
    fakes.kodi_settings = {"subtitles.fontsize": 28}
    fakes.kodi_setting_refused = {"subtitles.fontsize"}
    assert not KodiPlatformOps().set_kodi_setting("subtitles.fontsize", "400")
    assert fakes.kodi_settings["subtitles.fontsize"] == 28


def test_set_kodi_setting_lists_follow_the_delimiter_and_element_type_kodi_reports(fakes):  # Review Focus 4
    fakes.kodi_settings = {"locale.keyboardlayouts": ["English QWERTY"], "videolibrary.moviesetartwhitelist": ["poster"],
                           "videoplayer.autoplaynextitem": []}
    ops = KodiPlatformOps()
    assert ops.set_kodi_setting("locale.keyboardlayouts", "English QWERTY|Greek QWERTY")
    assert fakes.kodi_settings["locale.keyboardlayouts"] == ["English QWERTY", "Greek QWERTY"]
    assert ops.set_kodi_setting("videolibrary.moviesetartwhitelist", "poster, fanart")
    assert fakes.kodi_settings["videolibrary.moviesetartwhitelist"] == ["poster", "fanart"]
    assert ops.set_kodi_setting("videoplayer.autoplaynextitem", "0,1")
    assert fakes.kodi_settings["videoplayer.autoplaynextitem"] == [0, 1]
    assert [r["method"] for r in fakes.jsonrpc].count("Settings.GetSettings") == 1  # asked once per instance


def test_set_kodi_setting_list_item_of_the_wrong_kind_sends_nothing(fakes):
    fakes.kodi_settings = {"videoplayer.autoplaynextitem": []}
    assert not KodiPlatformOps().set_kodi_setting("videoplayer.autoplaynextitem", "0,x")
    assert "Settings.SetSettingValue" not in [r["method"] for r in fakes.jsonrpc]


def test_set_kodi_setting_a_float_does_not_pass_for_an_integer_in_the_fake(fakes):
    fakes.kodi_settings = {"a.b": 3}
    reply = fakes._set_kodi_setting("a.b", 3.5)
    assert reply == {"result": False}
