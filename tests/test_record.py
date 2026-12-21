import json
import os

import pytest
from helpers import read

from vagval.core.fs import LocalFS
from vagval.core.record import (
    Applying,
    InstallRecord,
    Pending,
    PresetMarker,
    WizardPaths,
    clear_preset_marker,
    read_preset_marker,
    write_preset_marker,
    clear_applying,
    clear_pending,
    read_applying,
    read_json,
    read_pending,
    read_record,
    write_applying,
    write_json,
    write_pending,
    write_record,
)

NOW = "2026-10-20 10:00:00"
REC = InstallRecord(
    build_id="main",
    name="Κύρια",
    version="2.0.0",
    kodi_min="21.0.0",
    kodi_max="21.89.99",
    addons=["plugin.video.seren", "skin.estuary"],
    installed_at=NOW,
)
PENDING = Pending(
    "main", "VagVal Main", "2.0.0", "fresh", "skin.estuary", ["inputstream.adaptive"], ["plugin.video.seren"]
)


class StuckFS(LocalFS):
    """A LocalFS that cannot delete anything (a locked file)."""

    def delete(self, p):
        return not os.path.exists(p)


def paths_for(tmp_path):
    return WizardPaths.from_home(str(tmp_path / "Βαγγέλης"))


def test_paths_live_in_the_wizard_data_folder(tmp_path):
    home = str(tmp_path / "h")
    p = WizardPaths.from_home(home)
    data = os.path.join(home, "userdata", "addon_data", "plugin.program.vagval")
    assert (p.home, p.data) == (home, data)
    assert (p.downloads, p.staging, p.keep, p.backups) == tuple(
        os.path.join(data, name) for name in ("downloads", "staging", "keep", "backups")
    )
    assert (p.record, p.pending, p.applying, p.settings_state) == tuple(
        os.path.join(data, name) for name in ("install.json", "pending.json", "applying.json", "state.json")
    )
    assert p.pending_logins == os.path.join(data, "keep", "pending_logins.json")


def test_record_defaults():
    assert REC.complete is False and REC.failed_binaries == []
    other = InstallRecord("x", "X", "1", "21.0.0", "21.89.99", [], NOW)
    other.failed_binaries.append("inputstream.adaptive")
    assert REC.failed_binaries == []  # each record has its own list
    assert PENDING.attempts == 0


def test_record_round_trip_unicode(tmp_path):
    p = paths_for(tmp_path)
    write_record(LocalFS(), p, REC)
    assert read_record(LocalFS(), p) == REC


def test_record_round_trip_keeps_complete_and_failed_binaries(tmp_path):
    p = paths_for(tmp_path)
    rec = InstallRecord("main", "Main", "2.0.0", "21.0.0", "21.89.99", ["a"], NOW, True, ["inputstream.adaptive"])
    write_record(LocalFS(), p, rec)
    assert read_record(LocalFS(), p) == rec


def test_write_json_is_utf8_and_not_escaped(tmp_path):
    path = str(tmp_path / "new" / "folder" / "a.json")
    write_json(LocalFS(), path, {"name": "Βαγγέλης"})
    raw = read(path)
    assert "Βαγγέλης".encode("utf-8") in raw and json.loads(raw.decode("utf-8")) == {"name": "Βαγγέλης"}
    assert read_json(LocalFS(), path) == {"name": "Βαγγέλης"}


@pytest.mark.parametrize("data", [b"", b"not json", b"[1, 2]", b'"text"', b"\xff\xfe\x00"])
def test_read_json_of_a_damaged_file_is_none(tmp_path, data):
    path = tmp_path / "a.json"
    path.write_bytes(data)
    assert read_json(LocalFS(), str(path)) is None


def test_read_json_accepts_a_byte_order_mark(tmp_path):
    path = tmp_path / "a.json"
    path.write_bytes(b"\xef\xbb\xbf" + b'{"a": 1}')
    assert read_json(LocalFS(), str(path)) == {"a": 1}


def test_missing_files_read_as_none(tmp_path):
    p, fs = paths_for(tmp_path), LocalFS()
    assert read_json(fs, p.record) is None
    assert (read_record(fs, p), read_pending(fs, p), read_applying(fs, p)) == (None, None, None)


def test_pending_round_trip_and_clear(tmp_path):
    p, fs = paths_for(tmp_path), LocalFS()
    write_pending(fs, p, PENDING)
    assert read_pending(fs, p) == PENDING
    clear_pending(fs, p)
    assert read_pending(fs, p) is None and not os.path.exists(p.pending)
    clear_pending(fs, p)  # nothing there: fine


def test_applying_round_trip_and_clear(tmp_path):
    p, fs = paths_for(tmp_path), LocalFS()
    applying = Applying("main", "2.0.0", os.path.join(p.backups, "auto-λ.zip"), NOW)
    write_applying(fs, p, applying)
    assert read_applying(fs, p) == applying
    clear_applying(fs, p)
    assert read_applying(fs, p) is None and not os.path.exists(p.applying)


def test_clear_that_cannot_remove_the_file_raises(tmp_path):
    p = paths_for(tmp_path)
    write_pending(LocalFS(), p, PENDING)
    write_applying(LocalFS(), p, Applying("main", "2.0.0", "", NOW))
    with pytest.raises(OSError):
        clear_pending(StuckFS(), p)
    with pytest.raises(OSError):
        clear_applying(StuckFS(), p)


@pytest.mark.parametrize(
    "doc",
    [
        {},
        {"build_id": "main"},
        dict(vars(REC), addons="plugin.video.seren"),
        dict(vars(REC), addons=["ok", 3]),
        dict(vars(REC), complete="yes"),
        dict(vars(REC), version=2),
        dict(vars(REC), failed_binaries=None),
    ],
)
def test_record_with_missing_or_wrong_fields_reads_as_none(tmp_path, doc):
    p = paths_for(tmp_path)
    write_json(LocalFS(), p.record, doc)
    assert read_record(LocalFS(), p) is None


def test_pending_written_before_the_apply_token_reads_with_none(tmp_path):
    p = paths_for(tmp_path)
    doc = dict(vars(PENDING))
    del doc["applied_at"]
    write_json(LocalFS(), p.pending, doc)
    assert read_pending(LocalFS(), p) == PENDING and PENDING.applied_at == ""


def test_pending_round_trip_keeps_the_apply_token(tmp_path):
    p, fs = paths_for(tmp_path), LocalFS()
    pending = Pending("main", "VagVal Main", "2.0.0", "fresh", "skin.estuary", [], [], attempts=2, applied_at=NOW)
    write_pending(fs, p, pending)
    assert read_pending(fs, p) == pending


@pytest.mark.parametrize("attempts", [True, "1", 1.5])
def test_pending_with_a_wrong_attempts_value_reads_as_none(tmp_path, attempts):
    p = paths_for(tmp_path)
    write_json(LocalFS(), p.pending, dict(vars(PENDING), attempts=attempts))
    assert read_pending(LocalFS(), p) is None


def test_optional_fields_default_and_unknown_fields_are_ignored(tmp_path):
    p = paths_for(tmp_path)
    doc = {k: v for k, v in vars(REC).items() if k not in ("complete", "failed_binaries")}
    doc["written_by"] = "a later wizard"
    write_json(LocalFS(), p.record, doc)
    assert read_record(LocalFS(), p) == REC


def test_paths_name_the_cache_folder(tmp_path):
    h = str(tmp_path / "h")
    assert WizardPaths.from_home(h).cache == os.path.join(h, "userdata", "addon_data", "plugin.program.vagval", "cache")


# ---- preset marker ---------------------------------------------------------------------------------


def test_preset_marker_round_trip_keeps_greek_text(tmp_path):
    fs, paths = LocalFS(), WizardPaths.from_home(str(tmp_path))
    m = PresetMarker(
        "confluence-gr", "Ελληνικό", "1.0.0", "smart", ["skin"], {"id": "confluence-gr", "name": "Ελληνικό"},
        done=["repository"], failed=["install:x"], attempts=1, applied_at="2026-12-19 10:00:00",
    )  # fmt: skip
    write_preset_marker(fs, paths, m)
    assert read_preset_marker(fs, paths) == m and "Ελληνικό".encode("utf-8") in read(paths.preset_marker)


def test_marker_whose_preset_is_not_an_object_reads_as_none(tmp_path):
    fs, paths = LocalFS(), WizardPaths.from_home(str(tmp_path))
    write_json(fs, paths.preset_marker, {
        "preset_id": "a", "name": "A", "version": "1", "mode": "smart", "parts": [], "preset": "x",
    })  # fmt: skip
    assert read_preset_marker(fs, paths) is None


def test_clear_preset_marker_when_missing_is_fine(tmp_path):
    fs, paths = LocalFS(), WizardPaths.from_home(str(tmp_path))
    clear_preset_marker(fs, paths)
    write_preset_marker(fs, paths, PresetMarker("a", "A", "1", "on_top", [], {}))
    clear_preset_marker(fs, paths)
    assert not os.path.exists(paths.preset_marker)


def test_install_record_reads_v2_files_without_parts(tmp_path):
    fs, paths = LocalFS(), WizardPaths.from_home(str(tmp_path))
    write_json(fs, paths.record, {
        "build_id": "main", "name": "M", "version": "2.0.0", "kodi_min": "21.0.0", "kodi_max": "21.89.99",
        "addons": ["a"], "installed_at": NOW,
    })  # fmt: skip
    rec = read_record(fs, paths)
    assert rec.parts == [] and rec.failed_parts == []


def test_paths_name_the_marker(tmp_path):
    from vagval import ADDON_ID

    assert WizardPaths.from_home(str(tmp_path)).preset_marker.endswith(os.path.join(ADDON_ID, "preset_pending.json"))
