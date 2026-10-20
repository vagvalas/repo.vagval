import os
import zipfile

import pytest
from helpers import FailingFS, fen_db, good_build_members, read, write_zip

from vagval.core import keepmap, staging
from vagval.core.catalog import BuildEntry
from vagval.core.fs import LocalFS
from vagval.core.keepmap import load_keepmap
from vagval.core.staging import StagingError, stage

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))

FEN_DB = "userdata/addon_data/plugin.video.fenlight/databases/settings.db"
GREEK = "userdata/addon_data/plugin.video.seren/λίστα.json"


def good_zip(tmp_path, **extra):
    members = good_build_members()
    members.update(extra)
    return write_zip(tmp_path / "build.zip", members)


def zip_with_dll(tmp_path):
    return good_zip(tmp_path, **{"addons/plugin.video.seren/native.dll": b"MZ native"})


def staged_files(root):
    return LocalFS().walk_files(root)


def entry(**over):
    fields = dict(
        id="main", builder="vagval", name="Main", version="2.0.0", kodi_min="21.0.0", kodi_max="21.89.99",
        url="https://example.invalid/main-2.0.0.zip", size=1, sha256="a" * 64, skin="skin.estuary",
    )
    fields.update(over)
    return BuildEntry(**fields)


class StuckFS(LocalFS):
    """A LocalFS whose rmtree leaves everything in place (a locked folder) and reports it, after `ok_calls` calls."""

    def __init__(self, ok_calls=0):
        self.ok_calls = ok_calls
        self.rmtree_calls = 0

    def rmtree(self, p):
        self.rmtree_calls += 1
        if self.rmtree_calls <= self.ok_calls:
            return super().rmtree(p)
        return [os.path.join(p, "locked.bin")]


# ---- the FailingFS helper ---------------------------------------------------------------------------


def test_failing_fs_fails_only_the_nth_write(tmp_path):
    fs = FailingFS(fail_on_write=2)
    fs.write_bytes(str(tmp_path / "a"), b"1")
    with pytest.raises(OSError, match="No space left on device"):
        fs.write_bytes(str(tmp_path / "b"), b"2")
    fs.write_bytes(str(tmp_path / "c"), b"3")
    assert (fs.writes, sorted(os.listdir(str(tmp_path)))) == (3, ["a", "c"])


def test_failing_fs_counts_only_writes_after_the_suffix(tmp_path):
    fs = FailingFS(fail_on_write=2, after_path_suffix="marker.txt")
    for name in ("a", "b", "c"):  # before the marker: not counted
        fs.write_bytes(str(tmp_path / name), b"x")
    fs.write_bytes(str(tmp_path / "sub" / "marker.txt"), b"x")  # the marker itself: not counted either
    assert fs.writes == 0
    fs.write_bytes(str(tmp_path / "d"), b"x")  # first counted write
    with pytest.raises(OSError):
        fs.write_bytes(str(tmp_path / "e"), b"x")  # second counted write
    assert not (tmp_path / "e").exists()


def test_failing_fs_counts_copies(tmp_path):
    (tmp_path / "src").write_bytes(b"x")
    fs = FailingFS(fail_on_write=1)
    with pytest.raises(OSError):
        fs.copy(str(tmp_path / "src"), str(tmp_path / "dst"))
    assert not (tmp_path / "dst").exists()


# ---- success ---------------------------------------------------------------------------------------


def test_stage_extracts(tmp_path):
    m = stage(good_zip(tmp_path), LocalFS(), sd := str(tmp_path / "st"), KM, "21.3.0")
    assert m.id == "main" and LocalFS().exists(os.path.join(sd, "addons", "plugin.video.seren", "addon.xml"))


def test_stage_writes_every_file_byte_for_byte_including_the_manifest(tmp_path):
    members = good_build_members()
    members[GREEK] = b'{"list": []}'
    stage(write_zip(tmp_path / "b.zip", members), LocalFS(), sd := str(tmp_path / "st"), KM, "21.3.0")
    assert staged_files(sd) == sorted(members)
    for name, data in members.items():
        assert read(os.path.join(sd, *name.split("/"))) == data


def test_stage_returns_the_manifest_it_validated(tmp_path):
    m = stage(good_zip(tmp_path), LocalFS(), str(tmp_path / "st"), KM, "21.3.0")
    assert (m.kind, m.id, m.version, m.kodi_min, m.kodi_max) == ("build", "main", "2.0.0", "21.0.0", "21.89.99")


def test_stage_empties_the_staging_folder_first(tmp_path):
    sd = tmp_path / "st"
    (sd / "addons" / "plugin.video.old").mkdir(parents=True)
    (sd / "addons" / "plugin.video.old" / "old.py").write_bytes(b"stale")
    (sd / "build.json").write_bytes(b"stale")
    stage(good_zip(tmp_path), LocalFS(), str(sd), KM, "21.3.0")
    assert "addons/plugin.video.old/old.py" not in staged_files(str(sd))
    assert read(str(sd / "build.json")) != b"stale"


def test_stage_skips_directory_entries(tmp_path):
    zip_path = good_zip(tmp_path, **{"addons/": b"", "addons/plugin.video.seren/resources/": b"", "userdata/addon_data/": b""})
    fs = FailingFS(fail_on_write=10 ** 6)  # never fails; counts the writes
    stage(zip_path, fs, sd := str(tmp_path / "st"), KM, "21.3.0")
    assert fs.writes == len(good_build_members())  # one write per file, none for the three folders
    assert staged_files(sd) == sorted(good_build_members())


@pytest.mark.parametrize("kodi", ["21.0.0", "21.89.99", "21.3.0-Omega"])
def test_stage_accepts_the_whole_range_inclusive(tmp_path, kodi):
    assert stage(good_zip(tmp_path), LocalFS(), str(tmp_path / "st"), KM, kodi).id == "main"


def test_stage_accepts_the_catalog_entry_it_matches(tmp_path):
    assert stage(good_zip(tmp_path), LocalFS(), str(tmp_path / "st"), KM, "21.3.0", entry()).id == "main"


def test_stage_extracts_a_backup_too(tmp_path):
    members = good_build_members(kind="backup")
    members["userdata/guisettings.xml"] = b"<settings/>"
    m = stage(write_zip(tmp_path / "b.zip", members), LocalFS(), sd := str(tmp_path / "st"), KM, "21.3.0")
    assert m.kind == "backup" and "userdata/guisettings.xml" in staged_files(sd)


# ---- rejected before anything is written ------------------------------------------------------------


def test_stage_rejects_wrong_kodi(tmp_path):
    e = pytest.raises(StagingError, stage, good_zip(tmp_path), LocalFS(), sd := str(tmp_path / "st"), KM, "20.5.0").value
    assert "outside" in e.problems[0] and not os.path.exists(sd)


def test_stage_names_the_version_and_the_range_it_is_outside(tmp_path):
    e = pytest.raises(StagingError, stage, good_zip(tmp_path), LocalFS(), str(tmp_path / "st"), KM, "20.5.0").value
    assert e.problems == ["Kodi 20.5.0 is outside 21.0.0–21.89.99"]
    assert "outside 21.0.0–21.89.99" in str(e)


@pytest.mark.parametrize("kodi", ["20.89.99", "21.90.0", "22.0.0"])
def test_stage_rejects_just_outside_the_range(tmp_path, kodi):
    e = pytest.raises(StagingError, stage, good_zip(tmp_path), LocalFS(), sd := str(tmp_path / "st"), KM, kodi).value
    assert "outside" in e.problems[0] and not os.path.exists(sd)


def test_stage_wrong_kodi_also_clears_what_was_in_staging(tmp_path):
    sd = tmp_path / "st"
    sd.mkdir()
    (sd / "stale.txt").write_bytes(b"stale")
    pytest.raises(StagingError, stage, good_zip(tmp_path), LocalFS(), str(sd), KM, "20.5.0")
    assert not sd.exists()


def test_stage_rejects_invalid_and_cleans(tmp_path):
    pytest.raises(StagingError, stage, zip_with_dll(tmp_path), LocalFS(), sd := str(tmp_path / "st"), KM, "21.3.0")
    assert not os.path.exists(sd)


def test_stage_reports_every_validation_problem(tmp_path):
    zip_path = good_zip(tmp_path, **{"kodi.log": b"x", "addons/plugin.video.seren/native.dll": b"MZ"})
    e = pytest.raises(StagingError, stage, zip_path, LocalFS(), str(tmp_path / "st"), KM, "21.3.0").value
    assert any("kodi.log" in p for p in e.problems) and any("binary addon" in p for p in e.problems)


def test_stage_rejects_a_zip_that_is_not_the_catalog_entry(tmp_path):
    e = pytest.raises(
        StagingError, stage, good_zip(tmp_path), LocalFS(), sd := str(tmp_path / "st"), KM, "21.3.0", entry(version="9.9.9")
    ).value
    assert any("version" in p for p in e.problems) and not os.path.exists(sd)


def test_stage_rejects_a_missing_zip(tmp_path):
    e = pytest.raises(StagingError, stage, str(tmp_path / "missing.zip"), LocalFS(), sd := str(tmp_path / "st"), KM, "21.3.0").value
    assert "cannot open the zip" in e.problems[0] and not os.path.exists(sd)


def test_stage_never_writes_outside_the_staging_folder(tmp_path):
    zip_path = good_zip(tmp_path, **{"../evil.txt": b"x"})
    pytest.raises(StagingError, stage, zip_path, LocalFS(), str(tmp_path / "st" / "inner"), KM, "21.3.0")
    assert not (tmp_path / "st" / "evil.txt").exists() and not (tmp_path / "evil.txt").exists()


def test_stage_checks_names_again_when_writing(tmp_path, monkeypatch):
    # Even if validation were to let an unsafe name through, nothing is written for it.
    zip_path = good_zip(tmp_path, **{"../evil.txt": b"x"})
    manifest = staging.validate_package(zip_path, KM)[0]
    monkeypatch.setattr(staging, "validate_package", lambda *a, **kw: (manifest, []))
    e = pytest.raises(StagingError, stage, zip_path, LocalFS(), str(tmp_path / "st" / "inner"), KM, "21.3.0").value
    assert "../evil.txt" in e.problems[0]
    assert not (tmp_path / "st" / "evil.txt").exists() and not (tmp_path / "st" / "inner").exists()


# ---- a failure while writing leaves nothing ----------------------------------------------------------


def test_stage_disk_full_cleans(tmp_path):
    pytest.raises(StagingError, stage, good_zip(tmp_path), FailingFS(fail_on_write=3), sd := str(tmp_path / "st"), KM, "21.3.0")
    assert not os.path.exists(sd)


@pytest.mark.parametrize("fail_on", [1, 3, len(good_build_members())])
def test_stage_disk_full_fails_part_way_and_leaves_nothing(tmp_path, fail_on):
    fs = FailingFS(fail_on_write=fail_on)
    e = pytest.raises(StagingError, stage, good_zip(tmp_path), fs, sd := str(tmp_path / "st"), KM, "21.3.0").value
    assert fs.writes == fail_on  # it got that far, and no further
    assert "No space left on device" in e.problems[0]
    assert isinstance(e.__cause__, OSError)
    assert not os.path.exists(sd)


def test_stage_corrupt_member_cleans(tmp_path):
    # Validation reads only the manifest, addon.xml files and login stores; a damaged data file shows up when it is read.
    path = str(tmp_path / "bad.zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as zf:
        for name, data in good_build_members().items():
            zf.writestr(name, data)
    with open(path, "rb") as fh:
        raw = fh.read()
    assert raw.count(b"print('seren')") == 1
    with open(path, "wb") as fh:
        fh.write(raw.replace(b"print('seren')", b"print('SEREN')"))  # same size, so the CRC no longer matches
    e = pytest.raises(StagingError, stage, path, LocalFS(), sd := str(tmp_path / "st"), KM, "21.3.0").value
    assert "seren.py" in e.problems[0] and isinstance(e.__cause__, zipfile.BadZipFile)
    assert not os.path.exists(sd)


def test_stage_failure_does_not_touch_anything_else(tmp_path):
    other = tmp_path / "home" / "addons" / "plugin.video.keep"
    other.mkdir(parents=True)
    (other / "keep.py").write_bytes(b"keep")
    pytest.raises(StagingError, stage, good_zip(tmp_path), FailingFS(fail_on_write=3), str(tmp_path / "home" / "staging"), KM, "21.3.0")
    assert read(str(other / "keep.py")) == b"keep" and not (tmp_path / "home" / "staging").exists()


def test_stage_failure_reports_a_staging_folder_that_cannot_be_removed(tmp_path):
    class Stuck(FailingFS):
        def rmtree(self, p):  # the first call (emptying before the unpack) works; the clean-up after the failure does not
            self.rmtree_calls = getattr(self, "rmtree_calls", 0) + 1
            return LocalFS.rmtree(self, p) if self.rmtree_calls == 1 else [os.path.join(p, "locked.bin")]

    e = pytest.raises(StagingError, stage, good_zip(tmp_path), Stuck(fail_on_write=3), str(tmp_path / "st"), KM, "21.3.0").value
    assert "No space left on device" in e.problems[0]
    assert any("could not be removed" in p for p in e.problems[1:])


def test_stage_clean_up_survives_an_fs_that_raises(tmp_path):
    class Raising(FailingFS):
        def rmtree(self, p):
            if self.writes:  # the clean-up after the failed write
                raise OSError("rmtree broke")
            return LocalFS.rmtree(self, p)

    e = pytest.raises(StagingError, stage, good_zip(tmp_path), Raising(fail_on_write=3), str(tmp_path / "st"), KM, "21.3.0").value
    assert "No space left on device" in e.problems[0]  # the cause of the failure is not replaced by the clean-up's


def test_stage_stops_when_the_staging_folder_cannot_be_emptied(tmp_path):
    fs = StuckFS()
    sd = tmp_path / "st"
    sd.mkdir()
    (sd / "locked.bin").write_bytes(b"x")
    e = pytest.raises(StagingError, stage, good_zip(tmp_path), fs, str(sd), KM, "21.3.0").value
    assert "staging" in e.problems[0] and "locked.bin" in e.problems[0]
    assert staged_files(str(sd)) == ["locked.bin"]  # nothing was unpacked on top of the stale files


def test_stage_wraps_an_unexpected_exception(tmp_path):
    class Broken(LocalFS):
        def rmtree(self, p):
            raise RuntimeError("boom")

    e = pytest.raises(StagingError, stage, good_zip(tmp_path), Broken(), str(tmp_path / "st"), KM, "21.3.0").value
    assert e.problems[0] == "staging failed: RuntimeError: boom" and isinstance(e.__cause__, RuntimeError)


def test_stage_interruption_also_cleans_and_goes_on(tmp_path):
    class Interrupted(FailingFS):
        def write_bytes(self, p, data):
            if self.writes == 2:
                raise KeyboardInterrupt()
            self.writes += 1
            LocalFS.write_bytes(self, p, data)

    pytest.raises(KeyboardInterrupt, stage, good_zip(tmp_path), Interrupted(fail_on_write=99), sd := str(tmp_path / "st"), KM, "21.3.0")
    assert not os.path.exists(sd)


def test_staging_error_keeps_its_problems():
    e = StagingError(["one", "two"])
    assert e.problems == ["one", "two"] and str(e) == "one; two" and isinstance(e, Exception)


def test_staging_dir_must_be_given(tmp_path):
    with pytest.raises(ValueError):
        stage(good_zip(tmp_path), LocalFS(), "", KM, "21.3.0")


# ---- tmp_dir ---------------------------------------------------------------------------------------


def test_stage_passes_tmp_dir_to_the_login_check(tmp_path, monkeypatch):
    members = good_build_members()
    members[FEN_DB] = fen_db(tmp_path, {"rd.token": ("empty_setting", "empty_setting")})
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    opened = []
    real = keepmap._db_filled

    def spy(path, entry):
        opened.append(path)
        return real(path, entry)

    monkeypatch.setattr(keepmap, "_db_filled", spy)
    stage(write_zip(tmp_path / "b.zip", members), LocalFS(), sd := str(tmp_path / "st"), KM, "21.3.0", tmp_dir=str(scratch))
    assert opened and all(path.startswith(str(scratch) + os.sep) for path in opened)
    assert list(scratch.iterdir()) == []
    assert FEN_DB in staged_files(sd)  # and the database itself was staged
