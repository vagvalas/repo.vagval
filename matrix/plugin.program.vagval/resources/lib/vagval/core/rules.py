"""What may and may not go into a backup zip. Pure Python, no Kodi imports."""

import re
import xml.etree.ElementTree as ET
from fnmatch import fnmatchcase
from typing import Iterable, Optional

# Never deleted by a restore or a reset.
PROTECTED_ADDONS = ("plugin.program.vagval", "script.module.certifi", "repository.vagval")

# Kodi settings the overlay never carries (fnmatch patterns, matched case-sensitively as Kodi writes the ids).
DEVICE_SETTING_PATTERNS = (
    "audiooutput.audiodevice",
    "audiooutput.passthrough*",
    "audiooutput.channels",
    "audiooutput.*",  # all of the audio output setup is the device's own
    "videoscreen.*",
    "videoplayer.adjustrefreshrate",
    "videoplayer.use*",  # hardware decoding and the display clock: what the device's hardware can do
    "videoplayer.hqscalers",
    "input.*",
    "services.devicename",
    "services.deviceuuid",  # the device's own identity (UPnP, Zeroconf): never one for many devices
    "window.*",  # the desktop window's size
    "powermanagement.*",
    "*path",  # the owner's local folders: pictures.screenshotpath, subtitles.custompath, audiocds.recordingpath
)
PRIVATE_SETTING_PATTERNS = (
    "*password*",
    "*username*",
    "network.httpproxy*",
    "services.webserver*",
    "services.esallinterfaces",
    "services.zeroconf",
    "services.airplay*",
    "services.upnp*",
    "pvrparental.*",  # the parental-control PIN and its switches
    "smb.*",  # the SMB client's workgroup, WINS server and protocol: this network's own
    "addons.unknownsources",  # a security switch (installing from zip files): each user's own choice
)

# A backup is a same-device rollback of userdata/ minus caches: it keeps the user's own databases,
# guisettings.xml, profiles.xml and peripheral_data/, and checks the Database folder file by file.
_BACKUP_FORBIDDEN_PREFIXES = ("userdata/Thumbnails/", "addons/packages/", "addons/temp/")
_NATIVE_FILE = re.compile(r"\.(dll|dylib|pyd)$|\.so(\.\d+)*$", re.IGNORECASE)
_NATIVE_LIBRARY_SUFFIXES = (".dll", ".so", ".dylib", ".pyd")
_DRIVE_LETTER = re.compile(r"[A-Za-z]:")
# A SQLite file, with the sidecars SQLite leaves next to it.
_DB_FILE = re.compile(r"\.(db|sqlite3?)(-wal|-shm|-journal)?$", re.IGNORECASE)
# Kodi's live Addons<N>.db and its thumbnail cache Textures<N>.db; both are rebuilt by Kodi.
_KODI_REBUILT_DB = re.compile(r"userdata/Database/(Addons|Textures)\d+\.db(-wal|-shm|-journal)?$", re.IGNORECASE)


def _parse_addon_xml(addon_xml: bytes) -> ET.Element:
    try:
        root = ET.fromstring(addon_xml)
    except ET.ParseError as exc:
        raise ValueError("addon.xml is not valid XML: %s" % exc)
    if root.tag != "addon":
        raise ValueError("addon.xml root element is <%s>, not <addon>" % root.tag)
    return root


def addon_id(addon_xml: bytes) -> str:
    """The addon id from addon.xml bytes; raises ValueError for unusable XML."""
    value = _parse_addon_xml(addon_xml).get("id", "").strip()
    if not value:
        raise ValueError("addon.xml has no addon id")
    return value


def is_repository_addon(addon_xml: bytes) -> bool:
    root = _parse_addon_xml(addon_xml)
    return any(ext.get("point") == "xbmc.addon.repository" for ext in root.findall("extension"))


def is_binary_addon(addon_xml: bytes, file_names: Iterable[str]) -> bool:
    """True when the addon ships native code (so it only works on the platform it was built for).

    Raises ValueError for unusable addon.xml.
    """
    root = _parse_addon_xml(addon_xml)
    for element in root.iter():
        for attr, value in element.attrib.items():
            if attr.startswith("library_"):
                return True
            if attr == "library" and value.lower().endswith(_NATIVE_LIBRARY_SUFFIXES):
                return True
    for platform in root.iter("platform"):
        tokens = (platform.text or "").split()
        if tokens and "all" not in tokens:
            return True
    return any(_NATIVE_FILE.search(name) for name in file_names)


def is_device_setting(setting_id: str) -> bool:
    """True for a setting of this device's own (audio output, screen, local folders, ...): a FULL reset keeps it."""
    return any(fnmatchcase(setting_id, p) for p in DEVICE_SETTING_PATTERNS)


def is_excluded_setting(setting_id: str) -> bool:
    """True for device-specific and login/remote-access settings, which the overlay never carries."""
    return any(fnmatchcase(setting_id, p) for p in DEVICE_SETTING_PATTERNS + PRIVATE_SETTING_PATTERNS)


def is_safe_member(name: str) -> bool:
    """True for a relative, POSIX-style zip member name that cannot escape its target folder.

    No segment may be "..", "." or empty ("a//b"): extractors normalise those away, so the name that was checked
    would not be the path that gets written. A directory entry may end in a single "/".
    """
    if not name or "\\" in name or "\x00" in name or name.startswith("/") or _DRIVE_LETTER.match(name):
        return False
    parts = name.split("/")
    if parts[-1] == "":  # directory entry
        parts.pop()
    return all(part not in ("", ".", "..") for part in parts)


def _violation(name: str, forbidden_prefixes: Iterable[str], forbidden_files: Iterable[str]) -> Optional[str]:
    """Why a member may not be in a package, given the forbidden prefixes and files."""
    if not is_safe_member(name):
        return "unsafe path"
    lower = name.lower()
    if lower.endswith(".log"):
        return "log file"
    for prefix in forbidden_prefixes:
        if lower.startswith(prefix.lower()):
            return "forbidden location %s" % prefix
    if lower in (f.lower() for f in forbidden_files):
        return "forbidden file"
    return None


def is_addon_database(name: str) -> bool:
    """True for a SQLite file (or one of its sidecars) below userdata/addon_data/."""
    return name.startswith("userdata/addon_data/") and bool(_DB_FILE.search(name))


def backup_path_violation(name: str) -> Optional[str]:
    """Why a zip member may not be in a backup, or None when it may.

    A backup keeps the user's own databases (MyVideos, MyMusic, ...) but never thumbnails, logs, package
    caches or the databases Kodi rebuilds.
    """
    reason = _violation(name, _BACKUP_FORBIDDEN_PREFIXES, ())
    if reason:
        return reason
    if _KODI_REBUILT_DB.match(name):
        return "database that Kodi rebuilds"
    return None
