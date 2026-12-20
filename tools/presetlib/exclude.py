"""presets/exclude.json: settings the owner keeps out of every preset, such as an addon's internal "already done"
flags, which would stop a new user from seeing a first-run step or a warning.

    {"schema": 1, "settings": ["plugin.video.umbrella:umbrella.externalWarning", "*:firsttimerun"]}

Each entry is "<addon id>:<setting id>", both compared exactly. The addon "*" means any addon or skin, but not Kodi's
own settings, which go under the pseudo addon id "guisettings" (as the preset maker names them). The preset maker
leaves listed settings out; the preset check fails a preset that carries one. Problems name "addon:setting", never a
value.
"""
import json
import re
from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Mapping, Tuple, Union

SCHEMA = 1
ANY_ADDON = "*"
KODI_SETTINGS = "guisettings"

SettingValue = Union[str, bool]

_ADDON_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")


class ExcludeError(Exception):
    """The exclude file is unreadable or malformed."""


@dataclass(frozen=True)
class ExcludeList:
    entries: FrozenSet[Tuple[str, str]] = frozenset()  # (addon id or "*", setting id)

    def excludes(self, addon_id: str, setting_id: str) -> bool:
        return (addon_id, setting_id) in self.entries or (
            addon_id != KODI_SETTINGS and (ANY_ADDON, setting_id) in self.entries)


def _entry(item: object) -> Tuple[str, str]:
    if not isinstance(item, str) or ":" not in item:
        raise ExcludeError("entry %r is not \"<addon>:<setting>\"" % (item,))
    addon_id, setting_id = item.split(":", 1)
    if not (addon_id == ANY_ADDON or _ADDON_ID.fullmatch(addon_id)) or not setting_id.strip():
        raise ExcludeError("entry %r is not \"<addon>:<setting>\"" % (item,))
    return addon_id, setting_id


def parse_exclude(data: bytes) -> ExcludeList:
    """The exclude file's bytes as an ExcludeList; raises ExcludeError naming what is wrong."""
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except ValueError as exc:  # includes UnicodeDecodeError and JSONDecodeError
        raise ExcludeError("not valid JSON: %s" % exc)
    if not isinstance(doc, dict) or isinstance(doc.get("schema"), bool) or doc.get("schema") != SCHEMA:
        raise ExcludeError("schema must be %d" % SCHEMA)
    settings = doc.get("settings")
    if not isinstance(settings, list):
        raise ExcludeError("settings must be a list of \"<addon>:<setting>\" entries")
    return ExcludeList(frozenset(_entry(item) for item in settings))


def read_exclude(path: str) -> ExcludeList:
    """The exclude file at path; a missing file is an empty list. Raises ExcludeError when it cannot be read or used."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except FileNotFoundError:
        return ExcludeList()
    except OSError as exc:
        raise ExcludeError("cannot read it: %s" % exc)
    return parse_exclude(data)


def excluded_settings(exclude: ExcludeList, addon_id: str, values: Mapping[str, SettingValue]) -> List[str]:
    """The settings in values the exclude list names for that addon, as sorted "addon_id:setting" entries."""
    return sorted("%s:%s" % (addon_id, k) for k in values if exclude.excludes(addon_id, k))


def without_excluded(exclude: ExcludeList, addon_id: str,
                     values: Mapping[str, SettingValue]) -> Dict[str, SettingValue]:
    return {k: v for k, v in values.items() if not exclude.excludes(addon_id, k)}
