"""make_backup / restore_backup and the way back from a failed change (_roll_back): the installer's Phase A."""

import dataclasses
import hashlib
import os
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from glob import glob

import pytest
from helpers import Clock, FailingFS, FakeUI, good_backup_members, make_profile, read, write_zip

from vagval.core import installer
from vagval.core.fs import LocalFS
from vagval.core.installer import InstallEnv, InstallOutcome, _drop_saved_logins, _roll_back, _unfinished_install
from vagval.core.installer import make_backup, restore_backup
from vagval.core.keepmap import load_keepmap
from vagval.core.manifest import load_manifest
from vagval.core.package import PackageError, plan_files
from vagval.core.record import (
    PRESET_LOGINS,
    Applying,
    InstallRecord,
    PresetMarker,
    WizardPaths,
    read_applying,
    read_json,
    read_pending,
    read_preset_marker,
    read_record,
    write_applying,
    write_json,
    write_preset_marker,
    write_record,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))
KODI = "21.3.0"
FREE = 10 * 1024 ** 3


# ---- fakes -----------------------------------------------------------------------------------------


def no_network(url, headers):
    raise AssertionError("the installer made a request: %s" % url)


class FullHomeFS(LocalFS):
    """Once applying.json has been written, every write outside the wizard's data folder fails: a disk too full
    for the restore or the backup, with just enough room left for the wizard's own small files."""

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


def env_for(tmp_path, kodi_version=KODI, free=FREE, ui=None, fs=None):
    """An InstallEnv over make_profile(tmp_path/home)."""
    home = make_profile(tmp_path / "home")
    return InstallEnv(
        fs=fs or LocalFS(),
        paths=WizardPaths.from_home(home),
        kodi_version=kodi_version,
        free_bytes=lambda: free,
        opener=no_network,
        km=KM,
        ui=ui or FakeUI(),
        now=Clock(),
    )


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


def backups(env, pattern="*.zip"):
    return sorted(glob(os.path.join(env.paths.backups, pattern)))


def put(path, data):
    LocalFS().write_bytes(path, data)


def saved_logins_file(env):
    return os.path.join(env.paths.keep, "logins.json")


def sidecar(backup_zip):
    return backup_zip + ".record.json"


def logins_sidecar(backup_zip):
    return backup_zip + ".logins.json"


def saved_logins(env, pending=None, preset=None):
    """The logins the wizard keeps outside the home: keep/pending_logins.json and keep/preset_logins.json."""
    if pending is not None:
        write_json(LocalFS(), env.paths.pending_logins, pending)
    if preset is not None:
        write_json(LocalFS(), os.path.join(env.paths.keep, PRESET_LOGINS), preset)


def damage_home(env):
    """Change the device after a backup: a login gone, a file nobody asked for."""
    put(os.path.join(env.paths.home, "userdata", "addon_data", "plugin.video.seren", "settings.xml"),
        b'<settings version="2"><setting id="general.playstyle">0</setting></settings>')  # fmt: skip
    put(os.path.join(env.paths.home, "userdata", "extra.xml"), b"<extra/>")


# ---- backups ---------------------------------------------------------------------------------------


def test_only_newest_auto_backup_kept(tmp_path):
    env = env_for(tmp_path)
    manual = make_backup(env, "manual")
    first = make_backup(env, "auto")
    second = make_backup(env, "auto")
    assert first != second and len(glob(env.paths.backups + "/auto-*.zip")) == 1
    assert backups(env, "auto-*.zip") == [second] and os.path.exists(manual)


def test_backup_name_and_manifest(tmp_path):
    env = env_for(tmp_path)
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
    env = env_for(tmp_path, kodi_version=kodi)
    manifest = zip_manifest(make_backup(env, "manual"))
    assert (manifest.kodi_min, manifest.kodi_max) == (low, high)


def test_backup_restores_after_a_kodi_point_update(tmp_path):
    env = env_for(tmp_path, kodi_version="21.3.0")
    backup = make_backup(env, "manual")
    env.kodi_version = "21.4.1"
    assert restore_backup(env, backup).ok


def test_backup_label_must_be_a_plain_word(tmp_path):
    env = env_for(tmp_path)
    with pytest.raises(ValueError):
        make_backup(env, "../manual")


def test_backup_never_carries_the_wizard_data(tmp_path):
    env = env_for(tmp_path)
    make_backup(env, "auto")
    with zipfile.ZipFile(make_backup(env, "manual")) as zf:
        names = zf.namelist()
    assert not [n for n in names if "plugin.program.vagval" in n]


def test_temporary_files_go_under_the_wizard_data_folder(tmp_path, monkeypatch):
    """R12/R13: the backup makes its temporary copies under the wizard's data folder (the restore makes none)."""
    env = env_for(tmp_path)
    folders = []
    real_mkdtemp = tempfile.mkdtemp

    def spy(*args, **kwargs):
        folders.append(kwargs.get("dir"))
        return real_mkdtemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkdtemp", spy)
    assert restore_backup(env, make_backup(env, "manual")).ok
    assert folders and set(folders) == {tmp_folder(env)}
    assert not os.path.exists(tmp_folder(env))


# ---- restore ---------------------------------------------------------------------------------------


def test_restore_backup_round_trip(tmp_path):
    env = env_for(tmp_path)
    b = make_backup(env, "manual")
    before = backup_view(env.paths.home)
    damage_home(env)
    assert seren_setting(env.paths.home, "trakt.auth") is None
    out = restore_backup(env, b)
    assert out.ok and seren_setting(env.paths.home, "trakt.auth") == "T"
    assert backup_view(env.paths.home) == before and os.path.exists(b)
    assert not os.path.exists(os.path.join(env.paths.home, "userdata", "extra.xml"))


def test_restore_brings_back_an_addons_own_databases(tmp_path):
    """C1: Fen Light's watched list is in the backup, so a restore puts it back as it was."""
    env = env_for(tmp_path)
    fen = os.path.join(env.paths.home, "userdata", "addon_data", "plugin.video.fenlight", "databases")
    put(os.path.join(fen, "watched.db"), b"what I watched")
    put(os.path.join(fen, "watched.db-wal"), b"and what I watched last night")
    b = make_backup(env, "manual")
    for name in ("watched.db", "watched.db-wal"):
        os.remove(os.path.join(fen, name))
    assert restore_backup(env, b).ok
    assert read(os.path.join(fen, "watched.db")) == b"what I watched"
    assert read(os.path.join(fen, "watched.db-wal")) == b"and what I watched last night"
    assert not os.path.exists(os.path.join(fen, "maincache.db"))  # a cache is never in a backup


def spy_applying(monkeypatch):
    """The Applying markers the installer writes, in order."""
    seen = []
    real = installer.write_applying

    def spy(fs, paths, applying):
        seen.append(applying)
        real(fs, paths, applying)

    monkeypatch.setattr(installer, "write_applying", spy)
    return seen


def test_restore_pending_carries_the_apply_token(tmp_path, monkeypatch):
    env = env_for(tmp_path)
    b = make_backup(env, "manual")
    seen = spy_applying(monkeypatch)
    assert restore_backup(env, b).ok
    assert [a.backup for a in seen] == [b]
    assert read_pending(env.fs, env.paths).applied_at == seen[0].started_at != ""


def test_restore_writes_a_restore_pending_and_cleans_up(tmp_path):
    env = env_for(tmp_path)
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


@pytest.mark.parametrize("what", ["wrong_kind", "corrupt"])
def test_restore_refuses_what_is_not_a_backup(tmp_path, what):
    env = env_for(tmp_path)
    path = str(tmp_path / "not-a-backup.zip")
    if what == "wrong_kind":
        write_zip(path, good_backup_members(kind="build"))
    else:
        put(path, b"PK not really a zip")
    before = digest_outside_data(env)
    out = restore_backup(env, path)
    assert not out.ok and out.reason == "invalid_backup" and out.detail and digest_outside_data(env) == before
    assert out.backup == path
    assert read_applying(env.fs, env.paths) is None and not os.path.exists(env.paths.staging)


def test_restore_apply_failure_leaves_the_marker_for_first_start(tmp_path):
    env = env_for(tmp_path)
    b = make_backup(env, "manual")
    env.fs = FailingFS(fail_on_write=3, after_path_suffix="applying.json")
    out = restore_backup(env, b)
    assert out.reason == "apply_failed" and "No space left on device" in out.detail and out.backup == b
    assert read_applying(env.fs, env.paths).backup == b and read_pending(env.fs, env.paths) is None


# ---- R22: a backup carries the install record ------------------------------------------------------

PREVIOUS = InstallRecord(
    "main", "VagVal Main", "1.0.0", "21.0.0", "21.89.99", ["plugin.video.seren"], "2026-01-01 00:00:00", complete=True
)
LATER = dataclasses.replace(PREVIOUS, version="2.0.0")


def test_backup_saves_the_install_record_next_to_it(tmp_path):
    env = env_for(tmp_path)
    write_record(env.fs, env.paths, PREVIOUS)
    b = make_backup(env, "manual")
    assert read(sidecar(b)) == read(env.paths.record)


def test_restore_brings_back_the_backed_up_install_record(tmp_path):
    env = env_for(tmp_path)
    write_record(env.fs, env.paths, PREVIOUS)
    b = make_backup(env, "manual")
    write_record(env.fs, env.paths, LATER)  # something was installed after the backup
    assert restore_backup(env, b).ok
    assert read_record(env.fs, env.paths) == dataclasses.replace(PREVIOUS, complete=False)  # first start completes it
    assert os.path.exists(sidecar(b))  # the backup can be restored again


def test_pruning_removes_the_sidecar_with_its_zip(tmp_path):
    env = env_for(tmp_path)
    write_record(env.fs, env.paths, PREVIOUS)
    first = make_backup(env, "auto")
    assert os.path.exists(sidecar(first))
    second = make_backup(env, "auto")
    assert sorted(os.listdir(env.paths.backups)) == sorted(os.path.basename(p) for p in (second, sidecar(second)))


# ---- an automatic backup carries the logins the wizard keeps outside the home --------------------------


def test_an_auto_backup_keeps_the_saved_logins_beside_it(tmp_path):
    env = env_for(tmp_path)
    pending = {
        "plugin.video.seren": {"trakt.auth": "P", "rd.auth": "R"}, "plugin.video.realdebrid": {"access_token": "A"},
    }  # fmt: skip
    saved_logins(env, pending=pending, preset={"plugin.video.seren": {"trakt.auth": "T"}})
    b = make_backup(env, "auto")
    assert read_json(env.fs, logins_sidecar(b)) == {  # pending first, then the preset's values win
        "plugin.video.seren": {"trakt.auth": "T", "rd.auth": "R"}, "plugin.video.realdebrid": {"access_token": "A"},
    }  # fmt: skip


def test_a_backup_without_saved_logins_has_no_logins_sidecar(tmp_path):
    env = env_for(tmp_path)
    assert not os.path.exists(logins_sidecar(make_backup(env, "auto")))
    saved_logins(env, pending={"plugin.video.seren": {"trakt.auth": "P"}})
    assert not os.path.exists(logins_sidecar(make_backup(env, "manual")))  # only automatic backups carry them


def test_pruning_removes_the_logins_sidecar_with_its_zip(tmp_path):
    env = env_for(tmp_path)
    saved_logins(env, pending={"plugin.video.seren": {"trakt.auth": "P"}})
    first = make_backup(env, "auto")
    assert os.path.exists(logins_sidecar(first))
    second = make_backup(env, "auto")
    kept = sorted(os.path.basename(x) for x in (second, logins_sidecar(second)))
    assert sorted(os.listdir(env.paths.backups)) == kept


def test_a_backup_whose_logins_cannot_be_kept_beside_it_leaves_nothing(tmp_path):
    env = env_for(tmp_path, fs=FailingFS(1, after_path_suffix=".record.json"))  # the logins sidecar is next
    write_record(LocalFS(), env.paths, PREVIOUS)
    saved_logins(env, pending={"plugin.video.seren": {"trakt.auth": "P"}})
    with pytest.raises(OSError):
        make_backup(env, "auto")
    assert backups(env, "*") == []  # a backup is its zip and its sidecars, or nothing


def test_restore_hands_the_logins_kept_beside_the_backup_to_the_login_retry(tmp_path):
    env = env_for(tmp_path)
    saved_logins(env, pending={"plugin.video.seren": {"trakt.auth": "T", "rd.auth": "R"}})
    b = make_backup(env, "auto")
    saved_logins(env, pending={"plugin.video.seren": {"trakt.auth": "NEWER"}, "script.trakt": {"user": "u"}})
    assert restore_backup(env, b).ok
    assert read_json(env.fs, env.paths.pending_logins) == {  # what waits now is newer and wins
        "plugin.video.seren": {"trakt.auth": "NEWER", "rd.auth": "R"}, "script.trakt": {"user": "u"},
    }  # fmt: skip


def test_restore_without_a_logins_sidecar_leaves_the_waiting_logins_alone(tmp_path):
    env = env_for(tmp_path)
    b = make_backup(env, "auto")
    assert restore_backup(env, b).ok and not os.path.exists(env.paths.pending_logins)


def test_a_roll_back_leaves_the_waiting_logins_to_the_change_that_failed(tmp_path):
    env = env_for(tmp_path)
    saved_logins(env, pending={"plugin.video.seren": {"trakt.auth": "T"}})
    b = make_backup(env, "auto")
    saved_logins(env, pending={"script.trakt": {"user": "u"}})  # the failed change put its own state back already
    assert _roll_back(env, b, None, OSError("x")).reason == "apply_failed_restored"
    assert read_json(env.fs, env.paths.pending_logins) == {"script.trakt": {"user": "u"}}


WAITING_PRESET = PresetMarker("confluence-gr", "Confluence GR", "1.0.0", "smart", ["skin"], {})  # its Phase B waits


def test_a_restore_forgets_a_waiting_preset_and_hands_its_logins_to_the_login_retry(tmp_path):
    env = env_for(tmp_path)
    b = make_backup(env, "manual")
    saved_logins(env, pending={"plugin.video.seren": {"trakt.auth": "P", "trakt.username": "U"}},
                 preset={"plugin.video.seren": {"trakt.auth": "S"}, "script.trakt": {"user": "u"}})  # fmt: skip
    write_preset_marker(env.fs, env.paths, WAITING_PRESET)
    assert restore_backup(env, b).ok
    assert read_preset_marker(env.fs, env.paths) is None  # Phase B never runs over the restored home
    assert read_json(env.fs, env.paths.pending_logins) == {  # the preset's saved logins win
        "plugin.video.seren": {"trakt.auth": "S", "trakt.username": "U"}, "script.trakt": {"user": "u"},
    }  # fmt: skip
    assert not os.path.exists(os.path.join(env.paths.keep, PRESET_LOGINS))


def test_a_restore_whose_waiting_preset_cannot_be_forgotten_fails(tmp_path):
    class StuckMarkerFS(LocalFS):
        def delete(self, p):
            return False if os.path.basename(p) == "preset_pending.json" else super().delete(p)

    env = env_for(tmp_path)
    b = make_backup(env, "manual")
    write_preset_marker(env.fs, env.paths, WAITING_PRESET)
    env.fs = StuckMarkerFS()
    out = restore_backup(env, b)
    assert out.reason == "apply_failed" and "preset_pending.json" in out.detail
    assert read_applying(env.fs, env.paths).backup == b  # first start forgets the marker and offers the backup again


def test_a_roll_back_leaves_a_waiting_preset_to_the_change_that_failed(tmp_path):
    env = env_for(tmp_path)
    b = make_backup(env, "manual")
    saved_logins(env, preset={"plugin.video.seren": {"trakt.auth": "S"}})
    write_preset_marker(env.fs, env.paths, WAITING_PRESET)  # the failed change put the older preset's state back
    assert _roll_back(env, b, None, OSError("x")).reason == "apply_failed_restored"
    assert read_preset_marker(env.fs, env.paths) == WAITING_PRESET
    assert read_json(env.fs, os.path.join(env.paths.keep, PRESET_LOGINS)) == {"plugin.video.seren": {"trakt.auth": "S"}}
    assert not os.path.exists(env.paths.pending_logins)


def test_backup_without_an_install_record_restores_to_no_record(tmp_path):
    env = env_for(tmp_path)  # make_profile's install.json is "{}": no usable record
    b = make_backup(env, "manual")
    assert not os.path.exists(sidecar(b))
    write_record(env.fs, env.paths, LATER)
    assert restore_backup(env, b).ok
    assert read_record(env.fs, env.paths) is None and not os.path.exists(env.paths.record)
    assert read_pending(env.fs, env.paths).mode == "restore"


def test_a_restore_whose_install_record_cannot_be_removed_fails(tmp_path):
    class StuckRecordFS(LocalFS):
        def delete(self, p):
            return False if os.path.basename(p) == "install.json" else super().delete(p)

    env = env_for(tmp_path)
    b = make_backup(env, "manual")
    env.fs = StuckRecordFS()
    out = restore_backup(env, b)
    assert out.reason == "apply_failed" and "install.json" in out.detail
    assert read_applying(env.fs, env.paths).backup == b  # first start offers the backup again


# ---- the way back from a failed change ------------------------------------------------------------


def test_roll_back_restores_the_backup_and_the_wizard_state(tmp_path):
    env = env_for(tmp_path)
    write_record(env.fs, env.paths, PREVIOUS)
    record_before = read(env.paths.record)
    b = make_backup(env, "auto")
    before = backup_view(env.paths.home)
    damage_home(env)
    put(saved_logins_file(env), b"{}")
    out = _roll_back(env, b, record_before, OSError("No space left on device"))
    assert not out.ok and out.reason == "apply_failed_restored" and "No space left on device" in out.detail
    assert out.backup == b and out.report is not None
    assert backup_view(env.paths.home) == before
    assert read(env.paths.record) == record_before  # the install record says what it said before
    assert read_applying(env.fs, env.paths) is None
    assert not os.path.exists(saved_logins_file(env))
    pending = read_pending(env.fs, env.paths)
    assert (pending.mode, pending.name, pending.build_id) == ("restore", "Backup", "backup")


def test_roll_back_without_a_record_removes_the_one_the_change_wrote(tmp_path):
    env = env_for(tmp_path)
    b = make_backup(env, "auto")
    write_record(env.fs, env.paths, LATER)
    assert _roll_back(env, b, None, OSError("x")).reason == "apply_failed_restored"
    assert not os.path.exists(env.paths.record)


def test_roll_back_without_backup_leaves_the_marker_and_the_saved_logins(tmp_path):
    env = env_for(tmp_path)
    put(saved_logins_file(env), b"{}")
    write_applying(env.fs, env.paths, Applying("main", "2.0.0", "", "2026-10-20 09:00:00"))
    out = _roll_back(env, "", None, OSError("No space left on device"))
    assert out.reason == "apply_failed" and out.backup == "" and "No space left on device" in out.detail
    applying = read_applying(env.fs, env.paths)
    assert applying is not None and applying.backup == ""  # first start reports the interrupted change
    assert read_pending(env.fs, env.paths) is None
    assert os.path.exists(saved_logins_file(env))  # the home is half-changed and has no backup: still needed


def test_roll_back_when_the_restore_fails_too_keeps_the_backup_for_first_start(tmp_path):
    env = env_for(tmp_path, fs=FullHomeFS(WizardPaths.from_home(str(tmp_path / "home")).data))
    b = make_backup(env, "auto")
    out = _roll_back(env, b, None, OSError("No space left on device"))
    assert out.reason == "apply_failed" and out.backup == b and os.path.exists(b)
    assert out.detail.count("No space left on device") == 2 and "restor" in out.detail
    applying = read_applying(env.fs, env.paths)
    assert applying is not None and applying.backup == b  # first start offers the backup again
    assert read_pending(env.fs, env.paths) is None
    env.fs = LocalFS()  # the disk has room again
    again = _unfinished_install(env)
    assert again is not None and again.reason == "unfinished_install" and again.backup == b


# ---- the plain-text logins saved for a change do not linger ---------------------------------------


def test_saved_logins_are_dropped(tmp_path):
    env = env_for(tmp_path)
    put(saved_logins_file(env), b"{}")
    _drop_saved_logins(env)
    assert not os.path.exists(saved_logins_file(env))
    _drop_saved_logins(env)  # nothing there: no error


# ---- temporary copies never fall back to the system temp folder -----------------------------------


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


def test_a_stray_file_at_the_tmp_folder_fails_the_backup_cleanly(tmp_path, mkdtemp_dirs):
    env = env_for(tmp_path)
    put(tmp_folder(env), b"not a folder")
    with pytest.raises(PackageError, match="cannot create"):
        make_backup(env, "manual")
    assert backups(env) == [] and mkdtemp_dirs == []


def test_a_restore_needs_no_tmp_folder(tmp_path, mkdtemp_dirs):
    """The package check reads the zip itself (M12: no temporary copies), so a restore makes no tmp folder and a
    stray file there does not stop it."""
    env = env_for(tmp_path)
    b = make_backup(env, "manual")
    del mkdtemp_dirs[:]
    put(tmp_folder(env), b"not a folder")
    assert restore_backup(env, b).ok and mkdtemp_dirs == []
    assert read(tmp_folder(env)) == b"not a folder"


# ---- an unfinished change keeps its backup --------------------------------------------------------


def test_a_change_is_refused_while_one_is_unfinished(tmp_path):
    env = env_for(tmp_path)
    b = make_backup(env, "auto")
    write_applying(env.fs, env.paths, Applying("main", "2.0.0", b, "2026-10-20 09:00:00"))
    out = _unfinished_install(env)
    assert out is not None and not out.ok and out.reason == "unfinished_install" and b in out.detail
    assert out.backup == b


def test_nothing_is_unfinished_without_a_marker(tmp_path):
    assert _unfinished_install(env_for(tmp_path)) is None


def test_auto_pruning_keeps_the_backup_an_unfinished_change_names(tmp_path):
    env = env_for(tmp_path)
    write_record(env.fs, env.paths, PREVIOUS)
    named = make_backup(env, "auto")
    write_applying(env.fs, env.paths, Applying("main", "2.0.0", named, "2026-10-20 09:00:00"))
    other = os.path.join(env.paths.backups, "auto-20260101-000000.zip")
    put(other, b"PK an older automatic backup")
    newest = make_backup(env, "auto")
    assert backups(env, "auto-*.zip") == sorted([named, newest])
    assert os.path.exists(sidecar(named)) and os.path.exists(sidecar(newest))


def test_auto_pruning_stops_when_the_applying_marker_is_unusable(tmp_path):
    env = env_for(tmp_path)
    older = make_backup(env, "auto")
    put(env.paths.applying, b"{not json")  # it may have named any backup: keep them all
    newest = make_backup(env, "auto")
    assert backups(env, "auto-*.zip") == [older, newest]


def test_restore_runs_while_a_change_is_unfinished(tmp_path):
    env = env_for(tmp_path)
    b = make_backup(env, "auto")
    write_applying(env.fs, env.paths, Applying("main", "2.0.0", b, "2026-10-20 09:00:00"))
    out = restore_backup(env, b)
    assert out.ok and read_applying(env.fs, env.paths) is None and not os.path.exists(env.paths.applying)



def login_attempts(env):
    return os.path.join(env.paths.keep, "login_attempts.json")


def test_logins_handed_to_the_login_retry_get_all_its_tries(tmp_path):
    env = env_for(tmp_path)
    write_json(env.fs, login_attempts(env), {"attempts": 2})  # an older batch has had two tries
    saved_logins(env, pending={"script.trakt": {"user": "u"}}, preset={"plugin.video.seren": {"trakt.auth": "S"}})
    installer.hand_preset_logins_to_retry(env.fs, env.paths)
    assert read_json(env.fs, env.paths.pending_logins) == {
        "script.trakt": {"user": "u"}, "plugin.video.seren": {"trakt.auth": "S"}}
    assert not os.path.exists(login_attempts(env))


def test_nothing_handed_to_the_login_retry_leaves_its_count(tmp_path):
    env = env_for(tmp_path)
    write_json(env.fs, login_attempts(env), {"attempts": 2})
    installer.hand_preset_logins_to_retry(env.fs, env.paths)  # no saved preset logins
    assert read_json(env.fs, login_attempts(env)) == {"attempts": 2}
    saved_logins(env, preset={})
    installer.hand_preset_logins_to_retry(env.fs, env.paths)  # an empty file: nothing to hand over
    assert read_json(env.fs, login_attempts(env)) == {"attempts": 2}


class CountingFS(LocalFS):
    """A LocalFS that records the path of every write."""

    def __init__(self):
        self.written = []

    def write_bytes(self, p, data):
        self.written.append(p)
        super().write_bytes(p, data)


def test_putting_back_a_file_that_is_already_as_it_was_writes_nothing(tmp_path):
    """F2: _put_back rewrites a file only when its bytes changed since the snapshot (a file a failed step never touched
    is left alone), and still puts back one that changed and removes one that was not there."""
    fs = CountingFS()
    same, changed, new = (str(tmp_path / name) for name in ("same.json", "changed.json", "new.json"))
    put(same, b"as it was")
    put(changed, b"before")
    before = installer._snapshot(fs, [same, changed, new])
    put(changed, b"after")
    put(new, b"made by the step that failed")
    installer._put_back_all(fs, before)
    assert fs.written == [changed]
    assert read(same) == b"as it was" and read(changed) == b"before" and not os.path.exists(new)
