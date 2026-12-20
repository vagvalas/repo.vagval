"""Setting values a published preset must never carry, besides logins (vagval.core.keepmap has those): the owner's
local paths and personal data.

Both rules take one addon's (or skin's) settings as {setting id: value}, the value text or true/false, and name what
they find as sorted "addon_id:setting" entries, never a value. The preset maker drops the local paths and refuses
the personal data; the preset check refuses both in the published presets.
"""
import re
from typing import Dict, List, Mapping, Union

SettingValue = Union[str, bool]

# A Windows drive ("C:\", "C:/"); "/", "~" and a UNC path ("\\server") are checked by startswith.
_DRIVE_PATH = re.compile(r"[A-Za-z]:[\\/]")
_LOCAL_PATH_STARTS = ("/", "~", "\\\\")
# A setting id that names personal data, and a value that is a switch or a number rather than some.
_PERSONAL_ID = re.compile(r"username|user_name|email|e-mail|account", re.IGNORECASE)
_NOT_PERSONAL_VALUE = re.compile(r"(true|false|[+-]?\d+(\.\d+)?)\Z", re.IGNORECASE)


def is_local_path(value: SettingValue) -> bool:
    """True for an absolute path on the owner's device: "/…", "~…", "\\\\server…" or "C:\\…" / "C:/…".
    special:// paths are Kodi's own and portable, and URLs are not paths: both are False, as is a true/false."""
    if isinstance(value, bool):
        return False
    text = value.strip()
    return text.startswith(_LOCAL_PATH_STARTS) or bool(_DRIVE_PATH.match(text))


def local_path_settings(addon_id: str, values: Mapping[str, SettingValue]) -> List[str]:
    """The settings in values that hold a local path, as sorted "addon_id:setting" entries."""
    return sorted("%s:%s" % (addon_id, k) for k, v in values.items() if is_local_path(v))


def without_local_paths(values: Mapping[str, SettingValue]) -> Dict[str, SettingValue]:
    return {k: v for k, v in values.items() if not is_local_path(v)}


def personal_problems(addon_id: str, values: Mapping[str, SettingValue]) -> List[str]:
    """The settings in values that look like personal data, as sorted "addon_id:setting" entries: an id naming a
    user name, an e-mail address or an account (any case) whose value is not blank, not true/false and not a
    number."""
    return sorted(
        "%s:%s" % (addon_id, k) for k, v in values.items()
        if not isinstance(v, bool) and v.strip() and _PERSONAL_ID.search(k) and not _NOT_PERSONAL_VALUE.match(v.strip())
    )  # fmt: skip
