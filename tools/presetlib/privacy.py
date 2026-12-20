"""Setting values a published preset must never carry, besides the logins vagval.core.keepmap finds by setting id:
the owner's local paths, device ids, URLs with a login in them, and personal data.

Each rule takes one addon's (or skin's, or Kodi's) settings as {setting id: value}, the value text or true/false,
and names what it finds as sorted "addon_id:setting" entries, never a value. The preset maker drops the local paths
and device ids and refuses the other two; the preset check refuses all four in the published presets.
"""
import re
from typing import Dict, List, Mapping, Union

SettingValue = Union[str, bool]

# A Windows drive ("C:\", "C:/"); "/", "~", a UNC path ("\\server") and the local-network and file URLs are checked
# by startswith (the URL schemes lower-cased).
_DRIVE_PATH = re.compile(r"[A-Za-z]:[\\/]")
_LOCAL_PATH_STARTS = ("/", "~", "\\\\")
_LOCAL_URL_STARTS = ("file://", "smb://", "nfs://")
# A UUID (8-4-4-4-12 hex digits, any case) as the whole value: some device's own identity, whatever the setting is
# called (the denylist in vagval.core.rules names the ones known).
_DEVICE_ID = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
# scheme://user@ or scheme://user:password@ anywhere in a value.
_URL_LOGIN = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/@\s]*@")
# A setting id that names personal data, and a value that is a switch or a number rather than some.
_PERSONAL_ID = re.compile(r"username|user_name|email|e-mail|account", re.IGNORECASE)
_NOT_PERSONAL_VALUE = re.compile(r"(true|false|[+-]?\d+(\.\d+)?)\Z", re.IGNORECASE)


def is_local_path(value: SettingValue) -> bool:
    """True for a path on the owner's device or network: "/…", "~…", "\\\\server…", "C:\\…" / "C:/…", file://,
    smb:// or nfs:// (any case). special:// paths are Kodi's own and portable, and other URLs are not paths: both are
    False, as is a true/false."""
    if isinstance(value, bool):
        return False
    text = value.strip()
    return (text.startswith(_LOCAL_PATH_STARTS) or text.lower().startswith(_LOCAL_URL_STARTS)
            or bool(_DRIVE_PATH.match(text)))


def local_path_settings(addon_id: str, values: Mapping[str, SettingValue]) -> List[str]:
    """The settings in values that hold a local path, as sorted "addon_id:setting" entries."""
    return sorted("%s:%s" % (addon_id, k) for k, v in values.items() if is_local_path(v))


def without_local_paths(values: Mapping[str, SettingValue]) -> Dict[str, SettingValue]:
    return {k: v for k, v in values.items() if not is_local_path(v)}


def is_device_id(value: SettingValue) -> bool:
    """True when the whole value (blanks around it aside) is a UUID, 8-4-4-4-12 hex digits in any case: a device's
    own identity, which no preset may hand to many devices. A UUID inside a longer text and a true/false are False."""
    return not isinstance(value, bool) and bool(_DEVICE_ID.fullmatch(value.strip()))


def device_id_settings(addon_id: str, values: Mapping[str, SettingValue]) -> List[str]:
    """The settings in values that hold a device id (is_device_id), as sorted "addon_id:setting" entries."""
    return sorted("%s:%s" % (addon_id, k) for k, v in values.items() if is_device_id(v))


def without_device_ids(values: Mapping[str, SettingValue]) -> Dict[str, SettingValue]:
    return {k: v for k, v in values.items() if not is_device_id(v)}


def has_url_login(value: SettingValue) -> bool:
    """True when the value holds a URL with a user name (and maybe a password) in it, scheme://user[:pass]@, whatever
    the scheme."""
    return not isinstance(value, bool) and bool(_URL_LOGIN.search(value))


def url_login_problems(addon_id: str, values: Mapping[str, SettingValue]) -> List[str]:
    """The settings in values holding a URL with a login in it (has_url_login), as sorted "addon_id:setting"
    entries."""
    return sorted("%s:%s" % (addon_id, k) for k, v in values.items() if has_url_login(v))


def personal_problems(addon_id: str, values: Mapping[str, SettingValue]) -> List[str]:
    """The settings in values that look like personal data, as sorted "addon_id:setting" entries: an id naming a
    user name, an e-mail address or an account (any case) whose value is not blank, not true/false and not a
    number."""
    return sorted(
        "%s:%s" % (addon_id, k) for k, v in values.items()
        if not isinstance(v, bool) and v.strip() and _PERSONAL_ID.search(k) and not _NOT_PERSONAL_VALUE.match(v.strip())
    )  # fmt: skip
