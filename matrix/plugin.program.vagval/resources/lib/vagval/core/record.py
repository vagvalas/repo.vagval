"""The wizard's own folder and the small JSON files that carry an install across a Kodi restart.

Everything lives in userdata/addon_data/plugin.program.vagval/ (WizardPaths):
- install.json (InstallRecord): the installed preset, as its Phase B writes it (complete, with its parts and failed
  parts). A restore puts back the record its backup was made with, complete=False until first start sets True.
- pending.json (Pending): first start still has work to do after a restore (binary addons, enabling, skin, logins).
  A restore that finished writes it with applied_at = the started_at of its applying.json, which tells first start
  it finished even when applying.json could not be removed.
- preset_pending.json (PresetMarker): a preset's Phase B still has work to do (after a smart reset, or an On top
  setup Kodi stopped).
- applying.json (Applying): a change is running (a restore, a smart or a FULL reset). Found at start without the token
  of its end (applied_at in pending.json or the preset marker, the FULL reset's full_reset_done.json, or a completed
  install record of that change), the change was interrupted.

A file that is missing, is not valid JSON, or does not have the fields of its type reads as None: a damaged state
file must not stop the wizard. A file that exists but cannot be read raises OSError. Pure Python, no Kodi imports;
the I/O goes through the FS passed in.
"""

import json
import os
from dataclasses import MISSING, asdict, dataclass, field, fields
from typing import Any, Dict, List, Optional, Type, TypeVar

from .. import ADDON_ID
from .fs import FS

_T = TypeVar("_T")

PRESET_LOGINS = "preset_logins.json"  # in paths.keep: the logins a smart reset saved for Phase B (v2's
# _drop_saved_logins never touches it)
FULL_RESET_ID = "full-reset"  # the build_id of a FULL reset's applying.json
FULL_RESET_DONE = "full_reset_done.json"  # in paths.data: a finished FULL reset's token, {"started_at": ...}
GAVE_UP_FILE = "gave_up.json"  # in paths.data: the pending marker first start gave up on, for retry_setup
LOGIN_ATTEMPTS = "login_attempts.json"  # in paths.keep, next to pending_logins.json: {"attempts": starts tried}


@dataclass(frozen=True)
class WizardPaths:
    home: str
    data: str
    downloads: str
    staging: str
    keep: str
    backups: str
    record: str
    pending: str
    applying: str
    pending_logins: str
    settings_state: str
    cache: str
    preset_marker: str

    @classmethod
    def from_home(cls, home: str) -> "WizardPaths":
        """The wizard's paths under a Kodi home (a real path: the Addons and settings databases are opened by it)."""
        data = os.path.join(home, "userdata", "addon_data", ADDON_ID)
        keep = os.path.join(data, "keep")
        return cls(
            home=home,
            data=data,
            downloads=os.path.join(data, "downloads"),
            staging=os.path.join(data, "staging"),
            keep=keep,
            backups=os.path.join(data, "backups"),
            record=os.path.join(data, "install.json"),
            pending=os.path.join(data, "pending.json"),
            applying=os.path.join(data, "applying.json"),
            pending_logins=os.path.join(keep, "pending_logins.json"),
            settings_state=os.path.join(data, "state.json"),
            cache=os.path.join(data, "cache"),
            preset_marker=os.path.join(data, "preset_pending.json"),
        )


@dataclass
class InstallRecord:
    build_id: str
    name: str
    version: str
    kodi_min: str
    kodi_max: str
    addons: List[str]  # the addon ids the preset installed (an older wizard's build: its manifest's "enable")
    installed_at: str
    complete: bool = False  # True once first start has finished
    failed_binaries: List[str] = field(default_factory=list)
    parts: List[str] = field(default_factory=list)  # a preset: the part keys it installed
    failed_parts: List[str] = field(default_factory=list)  # a preset: the part keys that failed


@dataclass
class Pending:
    build_id: str
    name: str
    version: str
    mode: str
    skin: str
    binary_addons: List[str]
    enable: List[str]
    attempts: int = 0
    applied_at: str = ""  # the started_at of the apply that wrote it; "" when no apply did (a retry)


@dataclass
class PresetMarker:
    """preset_pending.json: Phase B of a preset install still has work to do (see core/presets install)."""

    preset_id: str
    name: str
    version: str
    mode: str  # "on_top" | "smart"
    parts: List[str]
    preset: Dict[str, Any]  # presets.preset_to_dict(select_parts(...)): Phase B needs no network catalog
    done: List[str] = field(default_factory=list)  # finished Phase B step keys
    failed: List[str] = field(default_factory=list)  # failure strings
    attempts: int = 0
    applied_at: str = ""  # the started_at of the smart reset's applying.json once removal finished; "" otherwise


@dataclass
class Applying:
    build_id: str
    version: str
    backup: str  # the automatic backup to offer when the apply was interrupted; "" when there is none
    started_at: str


# ---- JSON ------------------------------------------------------------------------------------------


def read_json(fs: FS, path: str) -> Optional[dict]:
    """The JSON object stored at path; None when the file is missing or does not hold a JSON object."""
    if not fs.exists(path):
        return None
    try:
        doc = json.loads(fs.read_bytes(path).decode("utf-8-sig"))
    except ValueError:  # includes UnicodeDecodeError and JSONDecodeError
        return None
    return doc if isinstance(doc, dict) else None


def write_json(fs: FS, path: str, obj: Any) -> None:
    """Write obj as UTF-8 JSON (non-ASCII text as it is, not escaped), creating the parent folders."""
    fs.write_bytes(path, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def _is(value: Any, kind: Any) -> bool:
    if kind is bool:
        return isinstance(value, bool)
    if kind is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if kind is str:
        return isinstance(value, str)
    if kind == Dict[str, Any]:
        return isinstance(value, dict)
    if kind == List[str]:
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    raise TypeError("no check for field type %r" % (kind,))


def _load(cls: Type[_T], doc: Optional[dict]) -> Optional[_T]:
    """cls built from doc; None when a required field is missing or a field has the wrong type.

    Unknown keys are ignored.
    """
    if doc is None:
        return None
    values = {}
    for f in fields(cls):
        if f.name in doc:
            if not _is(doc[f.name], f.type):
                return None
            values[f.name] = doc[f.name]
        elif f.default is MISSING and f.default_factory is MISSING:
            return None
    return cls(**values)


def _remove(fs: FS, path: str) -> None:
    if not fs.delete(path):
        raise OSError("cannot remove %s" % path)


# ---- typed accessors -------------------------------------------------------------------------------


def read_record(fs: FS, paths: WizardPaths) -> Optional[InstallRecord]:
    return _load(InstallRecord, read_json(fs, paths.record))


def write_record(fs: FS, paths: WizardPaths, record: InstallRecord) -> None:
    write_json(fs, paths.record, asdict(record))


def read_pending(fs: FS, paths: WizardPaths) -> Optional[Pending]:
    return _load(Pending, read_json(fs, paths.pending))


def write_pending(fs: FS, paths: WizardPaths, pending: Pending) -> None:
    write_json(fs, paths.pending, asdict(pending))


def clear_pending(fs: FS, paths: WizardPaths) -> None:
    """Remove pending.json (nothing there is fine); raises OSError when it stays."""
    _remove(fs, paths.pending)


def read_applying(fs: FS, paths: WizardPaths) -> Optional[Applying]:
    return _load(Applying, read_json(fs, paths.applying))


def write_applying(fs: FS, paths: WizardPaths, applying: Applying) -> None:
    write_json(fs, paths.applying, asdict(applying))


def clear_applying(fs: FS, paths: WizardPaths) -> None:
    """Remove applying.json (nothing there is fine); raises OSError when it stays, since a stale one later reads as an
    interrupted apply."""
    _remove(fs, paths.applying)


def full_reset_done_path(paths: WizardPaths) -> str:
    return os.path.join(paths.data, FULL_RESET_DONE)


def gave_up_path(paths: WizardPaths) -> str:
    """gave_up.json: a Pending that first start gave up on (core/firstrun), read and written as pending.json is."""
    return os.path.join(paths.data, GAVE_UP_FILE)


def read_preset_marker(fs: FS, paths: WizardPaths) -> Optional[PresetMarker]:
    return _load(PresetMarker, read_json(fs, paths.preset_marker))


def write_preset_marker(fs: FS, paths: WizardPaths, marker: PresetMarker) -> None:
    write_json(fs, paths.preset_marker, asdict(marker))


def clear_preset_marker(fs: FS, paths: WizardPaths) -> None:
    """Remove preset_pending.json (nothing there is fine); raises OSError when it stays."""
    _remove(fs, paths.preset_marker)
