"""install_build / make_backup / restore_backup: Phase A, which may only change the Kodi home once apply starts."""

import base64
import dataclasses
import hashlib
import io
import os
import sqlite3
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta
from glob import glob

import pytest
from helpers import FailingFS, fen_db, good_build_members, make_profile, read, write_zip

from vagval.core import installer
from vagval.core.apply import KeepOptions
from vagval.core.catalog import BuildEntry
from vagval.core.fs import LocalFS
from vagval.core.installer import (
    InstallEnv,
    InstallOutcome,
    InstallUI,
    download_path,
    install_build,
    make_backup,
    restore_backup,
)
from vagval.core.keepmap import load_keepmap
from vagval.core.manifest import load_manifest
from vagval.core.package import PackageError, estimate_size, plan_files
from vagval.core.record import (
    Applying,
    InstallRecord,
    Pending,
    WizardPaths,
    read_applying,
    read_json,
    read_pending,
    read_record,
    write_applying,
    write_json,
    write_pending,
    write_record,
)
from vagval.core.space import install_need, unpack_need

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))
KODI = "21.3.0"
URL = "https://github.com/vagvalas/repo.vagval/releases/download/build-main-2.0.0/main-2.0.0.zip"
FREE = 10 * 1024 ** 3
FEN_DB = "userdata/addon_data/plugin.video.fenlight/databases/settings.db"


# ---- fakes -----------------------------------------------------------------------------------------


class FakeUI(InstallUI):
    """Records progress. cancel_at: cancelled() turns True once that stage has been reported."""

    def __init__(self, cancel_at=None, allow_no_backup=True):
        self.cancel_at = cancel_at
        self.allow_no_backup = allow_no_backup
        self.seen = []
        self.asked = []

    def progress(self, stage, percent):
        self.seen.append((stage, percent))

    def cancelled(self):
        return self.cancel_at is not None and any(stage == self.cancel_at for stage, _ in self.seen)

    def confirm_without_backup(self, need_mb, free_mb):
        self.asked.append((need_mb, free_mb))
        return self.allow_no_backup

    def stages(self):
        return list(dict.fromkeys(stage for stage, _ in self.seen))


class _Response:
    def __init__(self, data, status, drop):
        self.status = status
        self._data = data if status == 200 else b""
        self.headers = {"Content-Length": str(len(self._data))}
        self._drop = drop
        self._pos = 0

    def read(self, n=-1):
        if self._drop:
            raise ConnectionResetError("connection dropped")
        end = len(self._data) if n is None or n < 0 else self._pos + n
        chunk = self._data[self._pos : end]
        self._pos += len(chunk)
        return chunk

    def close(self):
        pass


class ZipServer:
    """An opener that serves data (status 200), or answers with `status`; with drop=True every read fails."""

    def __init__(self, data, status=200, drop=False):
        self.data, self.status, self.drop = data, status, drop
        self.requests = 0

    def __call__(self, url, headers):
        self.requests += 1
        return _Response(self.data, self.status, self.drop)


class Clock:
    """now(): local time as "YYYY-mm-dd HH:MM:SS", one second later on every call."""

    def __init__(self, start=datetime(2026, 10, 20, 10, 0, 0)):
        self.t = start

    def __call__(self):
        text = self.t.strftime("%Y-%m-%d %H:%M:%S")
        self.t += timedelta(seconds=1)
        return text


class Sleeper:
    def __init__(self):
        self.calls = []

    def __call__(self, seconds):
        self.calls.append(seconds)


class UnreadableFS(LocalFS):
    """A LocalFS that cannot read files with the given base name."""

    def __init__(self, name):
        self.name = name

    def read_bytes(self, p):
        if os.path.basename(p) == self.name:
            raise PermissionError(13, "Permission denied", p)
        return super().read_bytes(p)

    def iter_chunks(self, p, size=1 << 20):
        if os.path.basename(p) == self.name:
            raise PermissionError(13, "Permission denied", p)
        return super().iter_chunks(p, size)


class FullHomeFS(LocalFS):
    """Once applying.json has been written, every write outside the wizard's data folder fails: a disk too full for
    the build or the backup, with just enough room left for the wizard's own small files."""

    def __init__(self, data):
        self.data = data
        self.armed = False

    def write_bytes(self, p, data):
        if self.armed and not p.startswith(self.data + os.sep):
            raise OSError("No space left on device")
        super().write_bytes(p, data)
        if p.endswith("applying.json"):
            self.armed = True

    def copy(self, src, dst):
        self.write_bytes(dst, self.read_bytes(src))


# ---- builders --------------------------------------------------------------------------------------


def with_dll():
    members = good_build_members()
    members["addons/plugin.video.seren/native.dll"] = b"MZ native"
    return members


def env_for(tmp_path, kodi_version=KODI, free=FREE, ui=None, fs=None, members=None, sha=None, drop=False,
            status=200, **entry_over):  # fmt: skip
    """An InstallEnv over make_profile(tmp_path/home), and a catalog entry for a build zip the opener serves."""
    home = make_profile(tmp_path / "home")
    data = read(write_zip(tmp_path / "served.zip", members or good_build_members()))
    fields = dict(
        id="main", builder="vagval", name="VagVal Main", version="2.0.0", kodi_min="21.0.0", kodi_max="21.89.99",
        url=URL, size=len(data), sha256=sha or hashlib.sha256(data).hexdigest(), skin="skin.estuary",
    )  # fmt: skip
    fields.update(entry_over)
    env = InstallEnv(
        fs=fs or LocalFS(),
        paths=WizardPaths.from_home(home),
        kodi_version=kodi_version,
        free_bytes=lambda: free,
        opener=ZipServer(data, status=status, drop=drop),
        km=KM,
        ui=ui or FakeUI(),
        now=Clock(),
        sleep=Sleeper(),
    )
    return env, BuildEntry(**fields)


def tree_digest(home, exclude):
    """relative path -> sha256 of every file under home, except those under exclude."""
    out = {}
    for root, _dirs, files in os.walk(home):
        if root == exclude or root.startswith(exclude + os.sep):
            continue
        for name in files:
            path = os.path.join(root, name)
            out[os.path.relpath(path, home)] = hashlib.sha256(read(path)).hexdigest()
    return out


def digest_outside_data(env):
    return tree_digest(env.paths.home, exclude=env.paths.data)


def settings_of(data):
    return {s.get("id"): (s.text or "", s.get("default")) for s in ET.fromstring(data).iter("setting")}


def backup_view(home):
    """What a backup of home holds: member -> digest. guisettings.xml is compared by its settings, since apply
    re-serializes it when it merges the overlay."""
    view = {}
    for source, member in plan_files(LocalFS(), home, "backup", KM)[0]:
        data = read(source)
        view[member] = settings_of(data) if member == "userdata/guisettings.xml" else hashlib.sha256(data).hexdigest()
    return view


def seren_setting(home, setting_id):
    path = os.path.join(home, "userdata", "addon_data", "plugin.video.seren", "settings.xml")
    return {s.get("id"): s.text or "" for s in ET.fromstring(read(path)).iter("setting")}.get(setting_id)


def tmp_folder(env):
    return os.path.join(env.paths.data, "tmp")


def zip_manifest(path):
    with zipfile.ZipFile(path) as zf:
        return load_manifest(zf.read("build.json"))


def assert_nothing_left_over(env, entry):
    """The download, staging and temp folders are gone and no apply was started."""
    assert not os.path.exists(download_path(env.paths, entry))
    assert not os.path.exists(env.paths.staging)
    assert not os.path.exists(tmp_folder(env))
    assert read_applying(env.fs, env.paths) is None


def backups(env, pattern="*.zip"):
    return sorted(glob(os.path.join(env.paths.backups, pattern)))


def put(path, data):
    LocalFS().write_bytes(path, data)


def saved_logins_file(env):
    return os.path.join(env.paths.keep, "logins.json")


def sidecar(backup_zip):
    return backup_zip + ".record.json"


# ---- the happy path --------------------------------------------------------------------------------


def test_happy_path(tmp_path):
    env, entry = env_for(tmp_path)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.ok and read_pending(env.fs, env.paths).binary_addons == [] and read_applying(env.fs, env.paths) is None
    assert out.backup and os.path.exists(out.backup) and not os.path.exists(env.paths.staging)


def test_happy_path_records_and_cleans_up(tmp_path):
    env, entry = env_for(tmp_path)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.ok and out.reason == "" and out.report is not None
    pending = read_pending(env.fs, env.paths)
    assert (pending.build_id, pending.name, pending.version, pending.mode, pending.skin) == (
        "main", "VagVal Main", "2.0.0", "fresh", "skin.estuary",
    )  # fmt: skip
    assert pending.enable == ["plugin.video.seren", "repository.vagval", "skin.estuary"] and pending.attempts == 0
    assert read_record(env.fs, env.paths).build_id == "main"
    assert os.path.basename(out.backup).startswith("auto-") and backups(env) == [out.backup]
    assert_nothing_left_over(env, entry)
    assert env.ui.stages() == ["download", "check", "backup", "install"]
    assert ("install", 100) in env.ui.seen
    # The build is in place, and the device's logins are back on top of it.
    assert os.path.exists(os.path.join(env.paths.home, "userdata", "keymaps", "keyboard.xml"))
    assert seren_setting(env.paths.home, "trakt.auth") == "T"


def test_logins_whose_store_is_gone_wait_in_pending_logins(tmp_path):
    env, entry = env_for(tmp_path)
    out = install_build(env, entry, "fresh", KeepOptions())  # the build has no Fen Light: its settings DB is wiped
    assert out.report.pending_logins == {"plugin.video.fenlight": {"rd.token": "abc"}}
    assert read_json(env.fs, env.paths.pending_logins) == {"plugin.video.fenlight": {"rd.token": "abc"}}


def test_update_mode_removes_what_the_previous_version_dropped(tmp_path):
    env, entry = env_for(tmp_path)
    home = env.paths.home
    put(os.path.join(home, "addons", "plugin.video.dropped", "addon.xml"),
        b'<addon id="plugin.video.dropped" version="1.0.0" name="x"/>')  # fmt: skip
    put(os.path.join(home, "addons", "plugin.video.mine", "addon.xml"),
        b'<addon id="plugin.video.mine" version="1.0.0" name="x"/>')  # fmt: skip
    write_record(env.fs, env.paths, InstallRecord(
        "main", "VagVal Main", "1.0.0", "21.0.0", "21.89.99", ["plugin.video.seren", "plugin.video.dropped"], "x",
        complete=True,
    ))  # fmt: skip
    out = install_build(env, entry, "update", KeepOptions())
    assert out.ok and out.report.removed_addons == ["plugin.video.dropped"]
    assert not os.path.exists(os.path.join(home, "addons", "plugin.video.dropped"))
    assert os.path.exists(os.path.join(home, "addons", "plugin.video.mine"))
    assert read_pending(env.fs, env.paths).mode == "update"


def test_unknown_mode_is_refused(tmp_path):
    env, entry = env_for(tmp_path)
    with pytest.raises(ValueError):
        install_build(env, entry, "restore", KeepOptions())


# ---- failures before apply change nothing ----------------------------------------------------------


@pytest.mark.parametrize(
    "fault,reason",
    [
        (dict(kodi_version="20.5.0"), "kodi_version"),
        (dict(free=10), "no_space"),
        (dict(drop=True), "download:network"),
        (dict(sha="0" * 64), "download:checksum_mismatch"),
        (dict(status=404), "download:http_404"),
        (dict(url="http://example.invalid/main-2.0.0.zip"), "download:insecure_url"),
        (dict(members=with_dll()), "invalid_build"),
        (dict(version="2.0.1"), "invalid_build"),  # the zip's manifest is not the version the catalog lists
        (dict(ui=FakeUI(cancel_at="download")), "download:cancelled"),
        (dict(ui=FakeUI(cancel_at="check")), "cancelled"),
    ],
)
def test_failures_before_apply_change_nothing(tmp_path, fault, reason):
    env, entry = env_for(tmp_path, **fault)
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert not out.ok and out.reason == reason and digest_outside_data(env) == before
    assert_nothing_left_over(env, entry)
    assert backups(env) == [] and out.backup == ""


def test_download_failure_keeps_its_cause_and_retries_five_times(tmp_path):
    env, entry = env_for(tmp_path, drop=True)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "download:network" and "ConnectionResetError" in out.detail
    assert env.opener.requests == 5 and env.sleep.calls  # backed off between tries, without really sleeping


def test_invalid_build_detail_lists_the_problems(tmp_path):
    env, entry = env_for(tmp_path, members=with_dll(), version="2.0.1")
    out = install_build(env, entry, "fresh", KeepOptions())
    lines = out.detail.split("\n")
    assert out.reason == "invalid_build" and len(lines) >= 2
    assert any("binary addon" in line for line in lines) and any("version" in line for line in lines)


def test_a_file_left_at_the_download_path_is_never_used(tmp_path):
    env, entry = env_for(tmp_path, drop=True)
    stale = download_path(env.paths, entry)
    put(stale, env.opener.data)  # the complete, valid zip, from an earlier run
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "download:network" and not os.path.exists(stale) and digest_outside_data(env) == before


def test_download_path_stays_in_the_downloads_folder(tmp_path):
    env, entry = env_for(tmp_path, id="../../escape", version="1.0/../../x")
    path = download_path(env.paths, entry)
    assert os.path.dirname(path) == env.paths.downloads and path.endswith(".zip")
    env, entry = env_for(tmp_path / "plain")
    assert download_path(env.paths, entry) == os.path.join(env.paths.downloads, "main-2.0.0.zip")


def test_downloads_folder_that_cannot_be_written(tmp_path):
    env, entry = env_for(tmp_path)
    put(env.paths.downloads, b"a file where the folder should be")
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "download:write_failed" and out.detail and digest_outside_data(env) == before


def test_cancel_after_the_backup_keeps_the_backup_and_changes_nothing(tmp_path):
    env, entry = env_for(tmp_path, ui=FakeUI(cancel_at="backup"))
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "cancelled" and digest_outside_data(env) == before
    assert out.backup and backups(env) == [out.backup]
    assert_nothing_left_over(env, entry)


def test_no_backup_room_declined_changes_nothing(tmp_path):
    env, entry = env_for(tmp_path, ui=FakeUI(allow_no_backup=False))
    install = install_need(entry.size, entry.min_free_mb)
    env.free_bytes = lambda: install  # room for the install, none for the backup on top
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "cancelled" and digest_outside_data(env) == before
    assert env.opener.requests == 0 and backups(env) == []
    assert len(env.ui.asked) == 1 and env.ui.asked[0][1] == install // (1024 * 1024)
    assert env.ui.asked[0][0] > env.ui.asked[0][1]


def install_room(env, entry):
    """Free space for the install and nothing more: both the check before the download and the one after it pass."""
    with zipfile.ZipFile(io.BytesIO(env.opener.data)) as zf:
        unpacked = sum(info.file_size for info in zf.infolist())
    return max(install_need(entry.size, entry.min_free_mb), unpack_need(unpacked))


def test_no_backup_room_accepted_installs_without_backup(tmp_path):
    env, entry = env_for(tmp_path, ui=FakeUI(allow_no_backup=True))
    env.free_bytes = lambda: install_room(env, entry)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.ok and out.backup == "" and backups(env) == [] and len(env.ui.asked) == 1
    assert "backup" not in env.ui.stages()


def test_no_space_says_how_much(tmp_path):
    env, entry = env_for(tmp_path, free=10)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "no_space" and "MB" in out.detail and env.opener.requests == 0


def inflating_members():
    """A valid build that unpacks to far more than its zip: 8 MB of zeros, which compress to a few KB."""
    members = good_build_members()
    members["addons/plugin.video.seren/resources/zeros.bin"] = b"\0" * (8 * 1024 * 1024)
    return members


UNPACKED = sum(len(data) for data in inflating_members().values())


def test_no_space_once_the_download_shows_the_real_unpacked_size(tmp_path):
    env, entry = env_for(tmp_path, members=inflating_members())
    backup_need = estimate_size(env.fs, env.paths.home, "backup", KM)
    assert install_need(entry.size, entry.min_free_mb) < 1024 * 1024  # 4 x the zip passes the first check
    env.free_bytes = lambda: 4 * 1024 * 1024 + backup_need  # room for the zip and a backup, not for 2 x 8 MB
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "no_space" and out.detail.startswith("%d MB needed," % -(-2 * UNPACKED // (1024 * 1024)))
    assert env.opener.requests == 1 and env.ui.asked == [] and "check" not in env.ui.stages()
    assert digest_outside_data(env) == before and backups(env) == []
    assert_nothing_left_over(env, entry)


@pytest.mark.parametrize("accept", [False, True])
def test_room_for_the_unpacked_build_but_not_the_backup_asks_after_the_download(tmp_path, accept):
    env, entry = env_for(tmp_path, members=inflating_members(), ui=FakeUI(allow_no_backup=accept))
    backup_need = estimate_size(env.fs, env.paths.home, "backup", KM)
    env.free_bytes = lambda: 2 * UNPACKED + backup_need // 2
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert env.opener.requests == 1 and len(env.ui.asked) == 1  # asked once, after the download
    assert env.ui.asked[0] == (-(-(2 * UNPACKED + backup_need) // (1024 * 1024)), env.free_bytes() // (1024 * 1024))
    if accept:
        assert out.ok and out.backup == "" and backups(env) == [] and "backup" not in env.ui.stages()
    else:
        assert out.reason == "cancelled" and digest_outside_data(env) == before and backups(env) == []
        assert_nothing_left_over(env, entry)


def test_going_on_without_a_backup_is_asked_once(tmp_path):
    # The catalog's own minimum already leaves no room for the backup: the user agreed before the download.
    env, entry = env_for(tmp_path, members=inflating_members(), ui=FakeUI(allow_no_backup=True), min_free_mb=17)
    backup_need = estimate_size(env.fs, env.paths.home, "backup", KM)
    env.free_bytes = lambda: 17 * 1024 * 1024 + backup_need // 2  # 2 x the unpacked build fits too
    assert 2 * UNPACKED < env.free_bytes()
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.ok and out.backup == "" and len(env.ui.asked) == 1 and env.opener.requests == 1


def test_backup_failure_changes_nothing_and_keeps_the_older_backup(tmp_path):
    env, entry = env_for(tmp_path, fs=UnreadableFS("RssFeeds.xml"))
    older = os.path.join(env.paths.backups, "auto-20260101-000000.zip")
    put(older, b"PK an older automatic backup")
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "backup_failed" and "RssFeeds.xml" in out.detail and digest_outside_data(env) == before
    assert backups(env) == [older] and out.backup == ""
    assert_nothing_left_over(env, entry)


def test_locked_login_store_stops_before_apply(tmp_path, monkeypatch):
    """R9: a login database that cannot be read stops the install; the backup made just before is kept."""
    env, entry = env_for(tmp_path)
    locker = sqlite3.connect(os.path.join(env.paths.home, *FEN_DB.split("/")), isolation_level=None)
    locker.execute("BEGIN EXCLUSIVE")  # Fen Light holds its settings database
    real_connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda path, *args, **kwargs: real_connect(path, timeout=0.05))
    try:
        before = digest_outside_data(env)
        out = install_build(env, entry, "fresh", KeepOptions())
        assert out.reason == "logins_unreadable" and not out.ok and digest_outside_data(env) == before
    finally:
        locker.execute("ROLLBACK")
        locker.close()
    assert "plugin.video.fenlight" in out.detail and "locked" in out.detail
    assert out.backup and backups(env) == [out.backup]
    assert not os.path.exists(os.path.join(env.paths.keep, "logins.json"))
    assert_nothing_left_over(env, entry)


def test_login_store_io_error_stops_before_apply(tmp_path, monkeypatch):
    env, entry = env_for(tmp_path)

    def io_error(fs, home, km, skipped=None):
        raise PermissionError(13, "Permission denied", "settings.xml")

    monkeypatch.setattr(installer, "collect_logins", io_error)
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "logins_unreadable" and "Permission denied" in out.detail
    assert digest_outside_data(env) == before


def test_logins_are_not_read_when_not_kept(tmp_path, monkeypatch):
    env, entry = env_for(tmp_path)

    def must_not_run(fs, home, km, skipped=None):
        raise AssertionError("collect_logins ran")

    monkeypatch.setattr(installer, "collect_logins", must_not_run)
    out = install_build(env, entry, "fresh", KeepOptions(logins=False))
    assert out.ok and seren_setting(env.paths.home, "trakt.auth") is None


def test_a_login_store_of_another_layout_is_a_warning_not_a_refusal(tmp_path):
    env, entry = env_for(tmp_path)
    fen = os.path.join(env.paths.home, *FEN_DB.split("/"))
    os.remove(fen)
    with sqlite3.connect(fen) as conn:  # another Fen Light version: no setting_default column
        conn.execute("CREATE TABLE settings (setting_id text not null unique, setting_value text)")
        conn.execute("INSERT INTO settings VALUES ('rd.token', 'abc')")
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.ok and seren_setting(env.paths.home, "trakt.auth") == "T"
    (line,) = out.detail.splitlines()
    assert line.startswith("Logins not saved for: plugin.video.fenlight: ") and "no such column" in line


# ---- keep data -------------------------------------------------------------------------------------


def test_keep_data_is_saved_to_the_keep_folder_and_written_back(tmp_path):
    env, entry = env_for(tmp_path)
    home = env.paths.home
    put(os.path.join(home, "userdata", "advancedsettings.xml"), b"<advancedsettings>mine</advancedsettings>")
    keep = KeepOptions(logins=True, favourites=True, sources=False, advancedsettings=True)
    out = install_build(env, entry, "fresh", keep)
    assert out.ok
    logins = read_json(env.fs, os.path.join(env.paths.keep, "logins.json"))
    assert logins["plugin.video.seren"] == {"trakt.auth": "T"}
    assert logins["plugin.video.fenlight"] == {"rd.token": "abc"}
    files = read_json(env.fs, os.path.join(env.paths.keep, "files.json"))
    assert {key: base64.b64decode(value) for key, value in files.items()} == {
        "favourites": b"<favourites />\n",
        "advancedsettings": b"<advancedsettings>mine</advancedsettings>",
    }
    # The device's favourites, not the build's.
    assert read(os.path.join(home, "userdata", "favourites.xml")) == b"<favourites />\n"
    assert read(os.path.join(home, "userdata", "advancedsettings.xml")) == b"<advancedsettings>mine</advancedsettings>"
    assert not os.path.exists(os.path.join(home, "userdata", "sources.xml"))


def test_pending_logins_carry_over_for_stores_that_still_do_not_exist(tmp_path):
    env, entry = env_for(tmp_path)
    youtube = {"access_manager.json": base64.b64encode(b"{}").decode("ascii")}
    write_json(env.fs, env.paths.pending_logins, {
        "plugin.video.youtube": youtube,  # an earlier install's, still waiting: YouTube has no data folder yet
        "plugin.video.fenlight": {"rd.token": "stale"},  # read again from the device by this install
    })  # fmt: skip
    assert install_build(env, entry, "fresh", KeepOptions()).ok
    assert read_json(env.fs, env.paths.pending_logins) == {
        "plugin.video.youtube": youtube,
        "plugin.video.fenlight": {"rd.token": "abc"},
    }


def test_pending_logins_are_dropped_when_logins_are_not_kept(tmp_path):
    env, entry = env_for(tmp_path)
    write_json(env.fs, env.paths.pending_logins, {"plugin.video.fenlight": {"rd.token": "stale"}})
    assert install_build(env, entry, "fresh", KeepOptions(logins=False)).ok
    assert not os.path.exists(env.paths.pending_logins)


def test_pending_logins_trouble_is_a_warning_not_a_rollback(tmp_path):
    env, entry = env_for(tmp_path)
    os.makedirs(env.paths.pending_logins)  # a folder where the file should be: it can be neither read nor replaced
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.ok and out.reason == "" and "logins still to restore" in out.detail
    assert read_pending(env.fs, env.paths).mode == "fresh" and read_applying(env.fs, env.paths) is None


def test_temporary_files_go_under_the_wizard_data_folder(tmp_path, monkeypatch):
    """R12/R13: the backup and the staging check make their temporary copies under the wizard's data folder."""
    members = good_build_members()
    members[FEN_DB] = fen_db(tmp_path, {"rd.token": ("empty_setting", "empty_setting")})  # checked from a copy
    env, entry = env_for(tmp_path, members=members)
    folders = []
    real_mkdtemp = tempfile.mkdtemp

    def spy(*args, **kwargs):
        folders.append(kwargs.get("dir"))
        return real_mkdtemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkdtemp", spy)
    assert install_build(env, entry, "fresh", KeepOptions()).ok
    assert len(folders) >= 2 and set(folders) == {tmp_folder(env)}
    assert not os.path.exists(tmp_folder(env))


# ---- apply failures --------------------------------------------------------------------------------


def test_apply_failure_restores_backup(tmp_path):
    env, entry = env_for(tmp_path, fs=FailingFS(fail_on_write=5, after_path_suffix="applying.json"))
    before = backup_view(env.paths.home)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "apply_failed_restored" and backup_view(env.paths.home) == before


def test_apply_failure_rollback_puts_the_wizard_state_back(tmp_path):
    env, entry = env_for(tmp_path, fs=FailingFS(fail_on_write=5, after_path_suffix="applying.json"))
    record_before = read(env.paths.record)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert not out.ok and out.reason == "apply_failed_restored" and "No space left on device" in out.detail
    assert out.backup and os.path.exists(out.backup)
    assert read(env.paths.record) == record_before  # the install record says what it said before
    assert read_applying(env.fs, env.paths) is None
    pending = read_pending(env.fs, env.paths)
    assert (pending.mode, pending.name, pending.build_id) == ("restore", "Backup", "backup")
    assert not os.path.exists(env.paths.staging) and not os.path.exists(download_path(env.paths, entry))


def test_apply_failure_without_backup(tmp_path):
    env, entry = env_for(tmp_path, fs=FailingFS(fail_on_write=5, after_path_suffix="applying.json"))
    env.free_bytes = lambda: install_room(env, entry)  # the user agreed to go without a backup
    # An earlier install whose first start never finished: its marker must not run against a half-installed home.
    write_pending(env.fs, env.paths, Pending("old", "Old", "1.0.0", "fresh", "skin.estuary", [], []))
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "apply_failed" and out.backup == "" and "No space left on device" in out.detail
    applying = read_applying(env.fs, env.paths)
    assert applying is not None and applying.backup == ""  # first start reports the interrupted install
    assert read_pending(env.fs, env.paths) is None
    assert os.path.exists(saved_logins_file(env))  # R23: still needed, the home is half-installed and has no backup


def test_apply_failure_when_the_restore_fails_too(tmp_path):
    env, entry = env_for(tmp_path, fs=FullHomeFS(WizardPaths.from_home(str(tmp_path / "home")).data))
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "apply_failed" and out.backup and os.path.exists(out.backup)
    assert out.detail.count("No space left on device") == 2 and "restor" in out.detail
    applying = read_applying(env.fs, env.paths)
    assert applying is not None and applying.backup == out.backup  # first start offers the backup again
    assert read_pending(env.fs, env.paths) is None


# ---- backups ---------------------------------------------------------------------------------------


def test_only_newest_auto_backup_kept(tmp_path):
    env, _entry = env_for(tmp_path)
    manual = make_backup(env, "manual")
    first = make_backup(env, "auto")
    second = make_backup(env, "auto")
    assert first != second and len(glob(env.paths.backups + "/auto-*.zip")) == 1
    assert backups(env, "auto-*.zip") == [second] and os.path.exists(manual)


def test_backup_name_and_manifest(tmp_path):
    env, _entry = env_for(tmp_path)
    path = make_backup(env, "manual")
    assert path == os.path.join(env.paths.backups, "manual-20261020-100000.zip")
    manifest = zip_manifest(path)
    assert (manifest.kind, manifest.id, manifest.version, manifest.name) == (
        "backup", "backup", "20261020-100000", "Backup",
    )  # fmt: skip
    assert manifest.binary_addons == ["inputstream.adaptive"]
    assert not os.path.exists(tmp_folder(env)) and env.ui.stages() == ["backup"]


@pytest.mark.parametrize(
    "kodi,low,high",
    [("21.3.0", "21.0.0", "21.89.99"), ("20.5.0", "20.0.0", "20.89.99"), ("21.90.901", "21.90.0", "22.89.99")],
)
def test_backup_covers_the_whole_kodi_major(tmp_path, kodi, low, high):
    """R3: a backup stays restorable after a Kodi point update."""
    env, _entry = env_for(tmp_path, kodi_version=kodi)
    manifest = zip_manifest(make_backup(env, "manual"))
    assert (manifest.kodi_min, manifest.kodi_max) == (low, high)


def test_backup_restores_after_a_kodi_point_update(tmp_path):
    env, _entry = env_for(tmp_path, kodi_version="21.3.0")
    backup = make_backup(env, "manual")
    env.kodi_version = "21.4.1"
    assert restore_backup(env, backup).ok


def test_backup_label_must_be_a_plain_word(tmp_path):
    env, _entry = env_for(tmp_path)
    with pytest.raises(ValueError):
        make_backup(env, "../manual")


def test_backup_never_carries_the_wizard_data(tmp_path):
    env, _entry = env_for(tmp_path)
    make_backup(env, "auto")
    with zipfile.ZipFile(make_backup(env, "manual")) as zf:
        names = zf.namelist()
    assert not [n for n in names if "plugin.program.vagval" in n]


# ---- restore ---------------------------------------------------------------------------------------


def test_restore_backup_round_trip(tmp_path):
    env, entry = env_for(tmp_path)
    b = make_backup(env, "manual")
    before = backup_view(env.paths.home)
    assert install_build(env, entry, "fresh", KeepOptions(logins=False)).ok
    assert seren_setting(env.paths.home, "trakt.auth") is None
    out = restore_backup(env, b)
    assert out.ok and seren_setting(env.paths.home, "trakt.auth") == "T"
    assert backup_view(env.paths.home) == before and os.path.exists(b)


def spy_applying(monkeypatch):
    """The Applying markers the installer writes, in order (they are still written)."""
    seen = []
    real = installer.write_applying

    def spy(fs, paths, applying):
        seen.append(applying)
        real(fs, paths, applying)

    monkeypatch.setattr(installer, "write_applying", spy)
    return seen


def test_install_pending_carries_the_apply_token(tmp_path, monkeypatch):
    env, entry = env_for(tmp_path)
    seen = spy_applying(monkeypatch)
    assert install_build(env, entry, "fresh", KeepOptions()).ok
    assert [a.build_id for a in seen] == ["main"]
    assert read_pending(env.fs, env.paths).applied_at == seen[0].started_at != ""


def test_restore_pending_carries_the_apply_token(tmp_path, monkeypatch):
    env, _entry = env_for(tmp_path)
    b = make_backup(env, "manual")
    seen = spy_applying(monkeypatch)
    assert restore_backup(env, b).ok
    assert [a.backup for a in seen] == [b]
    assert read_pending(env.fs, env.paths).applied_at == seen[0].started_at != ""


def test_restore_writes_a_restore_pending_and_cleans_up(tmp_path):
    env, _entry = env_for(tmp_path)
    b = make_backup(env, "manual")
    out = restore_backup(env, b)
    assert out == InstallOutcome(ok=True, backup=b, report=out.report) and out.report is not None
    pending = read_pending(env.fs, env.paths)
    assert (pending.mode, pending.name, pending.build_id, pending.version) == (
        "restore", "Backup", "backup", "20261020-100000",
    )  # fmt: skip
    assert pending.binary_addons == ["inputstream.adaptive"]
    assert read_applying(env.fs, env.paths) is None
    assert not os.path.exists(env.paths.staging) and not os.path.exists(tmp_folder(env))


def test_restore_does_not_collect_keep_data(tmp_path, monkeypatch):
    env, _entry = env_for(tmp_path)
    b = make_backup(env, "manual")

    def must_not_run(fs, home, km, skipped=None):
        raise AssertionError("collect_logins ran")

    monkeypatch.setattr(installer, "collect_logins", must_not_run)
    assert restore_backup(env, b).ok


@pytest.mark.parametrize("what", ["build", "corrupt"])
def test_restore_refuses_what_is_not_a_backup(tmp_path, what):
    env, _entry = env_for(tmp_path)
    path = str(tmp_path / "not-a-backup.zip")
    if what == "build":
        write_zip(path, good_build_members())
    else:
        put(path, b"PK not really a zip")
    before = digest_outside_data(env)
    out = restore_backup(env, path)
    assert not out.ok and out.reason == "invalid_backup" and out.detail and digest_outside_data(env) == before
    assert out.backup == path
    assert read_applying(env.fs, env.paths) is None and not os.path.exists(env.paths.staging)


def test_restore_apply_failure_leaves_the_marker_for_first_start(tmp_path):
    env, _entry = env_for(tmp_path)
    b = make_backup(env, "manual")
    env.fs = FailingFS(fail_on_write=3, after_path_suffix="applying.json")
    out = restore_backup(env, b)
    assert out.reason == "apply_failed" and "No space left on device" in out.detail and out.backup == b
    assert read_applying(env.fs, env.paths).backup == b and read_pending(env.fs, env.paths) is None


# ---- R22: a backup carries the install record ------------------------------------------------------

PREVIOUS = InstallRecord(
    "main", "VagVal Main", "1.0.0", "21.0.0", "21.89.99", ["plugin.video.seren"], "2026-01-01 00:00:00", complete=True
)


def test_backup_saves_the_install_record_next_to_it(tmp_path):
    env, _entry = env_for(tmp_path)
    write_record(env.fs, env.paths, PREVIOUS)
    b = make_backup(env, "manual")
    assert read(sidecar(b)) == read(env.paths.record)


def test_restore_brings_back_the_backed_up_build_record(tmp_path):
    env, entry = env_for(tmp_path)
    write_record(env.fs, env.paths, PREVIOUS)
    b = make_backup(env, "manual")
    assert install_build(env, entry, "fresh", KeepOptions()).ok
    assert read_record(env.fs, env.paths).version == "2.0.0"
    assert restore_backup(env, b).ok
    assert read_record(env.fs, env.paths) == dataclasses.replace(PREVIOUS, complete=False)  # first start completes it
    assert os.path.exists(sidecar(b))  # the backup can be restored again


def test_pruning_removes_the_sidecar_with_its_zip(tmp_path):
    env, _entry = env_for(tmp_path)
    write_record(env.fs, env.paths, PREVIOUS)
    first = make_backup(env, "auto")
    assert os.path.exists(sidecar(first))
    second = make_backup(env, "auto")
    assert sorted(os.listdir(env.paths.backups)) == sorted(os.path.basename(p) for p in (second, sidecar(second)))


def test_backup_without_an_install_record_restores_to_no_build(tmp_path):
    env, entry = env_for(tmp_path)  # make_profile's install.json is "{}": no usable record
    b = make_backup(env, "manual")
    assert not os.path.exists(sidecar(b))
    assert install_build(env, entry, "fresh", KeepOptions()).ok  # a build is installed after the backup
    assert restore_backup(env, b).ok
    assert read_record(env.fs, env.paths) is None and not os.path.exists(env.paths.record)  # Home: no build
    assert read_pending(env.fs, env.paths).mode == "restore"


def test_a_restore_whose_install_record_cannot_be_removed_fails(tmp_path):
    class StuckRecordFS(LocalFS):
        def delete(self, p):
            return False if os.path.basename(p) == "install.json" else super().delete(p)

    env, _entry = env_for(tmp_path)
    b = make_backup(env, "manual")
    env.fs = StuckRecordFS()
    out = restore_backup(env, b)
    assert out.reason == "apply_failed" and "install.json" in out.detail
    assert read_applying(env.fs, env.paths).backup == b  # first start offers the backup again


# ---- R23: the plain-text logins saved for an install do not linger ---------------------------------


class FailingWriteFS(LocalFS):
    """A LocalFS that cannot write files with the given base name."""

    def __init__(self, name):
        self.name = name

    def write_bytes(self, p, data):
        if os.path.basename(p) == self.name:
            raise OSError("No space left on device")
        super().write_bytes(p, data)


class StuckLoginsFS(LocalFS):
    """A LocalFS that cannot remove keep/logins.json."""

    def delete(self, p):
        return False if os.path.basename(p) == "logins.json" else super().delete(p)


def build_with_fen_store(tmp_path):
    """A build that ships Fen Light's settings DB (logged out), so every saved login can be applied at once."""
    members = good_build_members()
    members[FEN_DB] = fen_db(tmp_path, {"rd.token": ("empty_setting", "empty_setting")})
    return members


def test_saved_logins_are_removed_after_a_clean_install(tmp_path):
    env, entry = env_for(tmp_path, members=build_with_fen_store(tmp_path))
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.ok and out.report.pending_logins == {} and out.detail == ""
    assert not os.path.exists(saved_logins_file(env))
    assert seren_setting(env.paths.home, "trakt.auth") == "T"


def test_saved_logins_stay_for_first_start_while_logins_are_pending(tmp_path):
    env, entry = env_for(tmp_path)  # the build has no Fen Light: its settings DB is wiped and its login waits
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.ok and out.report.pending_logins and os.path.exists(saved_logins_file(env))


def test_saved_logins_that_cannot_be_removed_are_a_warning(tmp_path):
    env, entry = env_for(tmp_path, fs=StuckLoginsFS(), members=build_with_fen_store(tmp_path))
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.ok and "saved logins" in out.detail


def test_saved_logins_are_removed_after_a_rolled_back_install(tmp_path):
    env, entry = env_for(tmp_path, fs=FailingFS(fail_on_write=5, after_path_suffix="applying.json"))
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "apply_failed_restored" and not os.path.exists(saved_logins_file(env))


@pytest.mark.parametrize("unwritable", ["files.json", "applying.json"])
def test_saved_logins_are_removed_when_the_install_stops_after_saving_them(tmp_path, unwritable):
    env, entry = env_for(tmp_path, fs=FailingWriteFS(unwritable))
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "save_failed" and digest_outside_data(env) == before
    assert not os.path.exists(saved_logins_file(env))


# ---- review fix 1: temporary copies never fall back to the system temp folder ----------------------


class TmpFailsFS(LocalFS):
    """A LocalFS that cannot create the wizard's tmp folder after `ok_calls` successful tries."""

    def __init__(self, ok_calls=0):
        self.ok_calls = ok_calls
        self.calls = 0

    def makedirs(self, p):
        if os.path.basename(p) == "tmp":
            self.calls += 1
            if self.calls > self.ok_calls:
                raise PermissionError(13, "Permission denied", p)
        super().makedirs(p)


@pytest.fixture
def mkdtemp_dirs(monkeypatch):
    """The dir= of every tempfile.mkdtemp call."""
    folders = []
    real_mkdtemp = tempfile.mkdtemp

    def spy(*args, **kwargs):
        folders.append(kwargs.get("dir"))
        return real_mkdtemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkdtemp", spy)
    return folders


def test_a_stray_file_at_the_tmp_folder_fails_staging_cleanly(tmp_path, mkdtemp_dirs):
    env, entry = env_for(tmp_path)
    put(tmp_folder(env), b"not a folder")
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "invalid_build" and "cannot create %s" % tmp_folder(env) in out.detail
    assert digest_outside_data(env) == before and backups(env) == [] and mkdtemp_dirs == []
    assert read_applying(env.fs, env.paths) is None


def test_a_stray_file_at_the_tmp_folder_fails_the_backup_cleanly(tmp_path, mkdtemp_dirs):
    env, _entry = env_for(tmp_path)
    put(tmp_folder(env), b"not a folder")
    with pytest.raises(PackageError, match="cannot create"):
        make_backup(env, "manual")
    assert backups(env) == [] and mkdtemp_dirs == []


def test_a_stray_file_at_the_tmp_folder_fails_a_restore_cleanly(tmp_path, mkdtemp_dirs):
    env, _entry = env_for(tmp_path)
    b = make_backup(env, "manual")
    del mkdtemp_dirs[:]
    put(tmp_folder(env), b"not a folder")
    before = digest_outside_data(env)
    out = restore_backup(env, b)
    assert out.reason == "invalid_backup" and "cannot create %s" % tmp_folder(env) in out.detail
    assert digest_outside_data(env) == before and mkdtemp_dirs == []


def test_a_tmp_folder_that_cannot_be_made_for_the_backup_fails_it_cleanly(tmp_path, mkdtemp_dirs):
    env, entry = env_for(tmp_path, fs=TmpFailsFS(ok_calls=1))  # staging gets its tmp folder, the backup does not
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert out.reason == "backup_failed" and "cannot create %s" % tmp_folder(env) in out.detail
    assert "Permission denied" in out.detail and digest_outside_data(env) == before and backups(env) == []
    assert set(mkdtemp_dirs) <= {tmp_folder(env)}


# ---- review fix 2: an unfinished install keeps its backup ------------------------------------------


def test_install_refuses_to_start_while_an_install_is_unfinished(tmp_path):
    env, entry = env_for(tmp_path)
    b = make_backup(env, "auto")
    write_applying(env.fs, env.paths, Applying("main", "2.0.0", b, "2026-10-20 09:00:00"))
    marker, seen = read(env.paths.applying), list(env.ui.seen)
    before = digest_outside_data(env)
    out = install_build(env, entry, "fresh", KeepOptions())
    assert not out.ok and out.reason == "unfinished_install" and b in out.detail and out.backup == b
    assert digest_outside_data(env) == before and read(env.paths.applying) == marker
    assert backups(env) == [b] and env.opener.requests == 0 and env.ui.seen == seen  # not even a progress update


def test_retrying_after_an_unrestorable_apply_keeps_the_backup(tmp_path):
    """The review scenario: apply fails, the restore fails too, and the user simply tries again."""
    env, entry = env_for(tmp_path, fs=FullHomeFS(WizardPaths.from_home(str(tmp_path / "home")).data))
    write_record(env.fs, env.paths, PREVIOUS)
    first = install_build(env, entry, "fresh", KeepOptions())
    assert first.reason == "apply_failed" and first.backup
    env.fs = LocalFS()  # the disk has room again
    again = install_build(env, entry, "fresh", KeepOptions())
    assert again.reason == "unfinished_install" and again.backup == first.backup
    assert os.path.exists(first.backup) and os.path.exists(sidecar(first.backup))
    assert read_applying(env.fs, env.paths).backup == first.backup


def test_auto_pruning_keeps_the_backup_an_unfinished_install_names(tmp_path):
    env, _entry = env_for(tmp_path)
    write_record(env.fs, env.paths, PREVIOUS)
    named = make_backup(env, "auto")
    write_applying(env.fs, env.paths, Applying("main", "2.0.0", named, "2026-10-20 09:00:00"))
    other = os.path.join(env.paths.backups, "auto-20260101-000000.zip")
    put(other, b"PK an older automatic backup")
    newest = make_backup(env, "auto")
    assert backups(env, "auto-*.zip") == sorted([named, newest])
    assert os.path.exists(sidecar(named)) and os.path.exists(sidecar(newest))


def test_auto_pruning_stops_when_the_applying_marker_is_unusable(tmp_path):
    env, _entry = env_for(tmp_path)
    older = make_backup(env, "auto")
    put(env.paths.applying, b"{not json")  # it may have named any backup: keep them all
    newest = make_backup(env, "auto")
    assert backups(env, "auto-*.zip") == [older, newest]


def test_restore_runs_while_an_install_is_unfinished(tmp_path):
    env, _entry = env_for(tmp_path)
    b = make_backup(env, "auto")
    write_applying(env.fs, env.paths, Applying("main", "2.0.0", b, "2026-10-20 09:00:00"))
    out = restore_backup(env, b)
    assert out.ok and read_applying(env.fs, env.paths) is None and not os.path.exists(env.paths.applying)
