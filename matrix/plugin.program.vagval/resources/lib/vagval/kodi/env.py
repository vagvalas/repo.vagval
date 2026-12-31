"""Kodi adapters: KodiFS (the FS over xbmcvfs) and KodiPlatformOps (the KodiOps over builtins and JSON-RPC), plus
the small questions the wizard asks Kodi (platform, version, folders, free space, a CA bundle).

File access goes through xbmcvfs because on tvOS, for one, the files in userdata only work through it. The
contract is the one in vagval.core.fs: a failed write raises OSError, delete says True for a path that is not there,
rmtree returns what it could not remove.

Waits go through xbmc.Monitor().waitForAbort and stop at once when Kodi is shutting down.
"""

import datetime
import json
import os
import shutil
import socket
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple, Union

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from vagval import ADDON_ID
from vagval.core.dns import help_platform
from vagval.core.download import Opener, make_opener
from vagval.core.firstrun import FULL_RESET_NAME, WIZARD_TITLE, KodiOps
from vagval.core.fs import CHUNK, FS
from vagval.core.presetrun import PresetOps, coerce_setting_value

# ---- paths and strings -------------------------------------------------------------------------------


def _sep(p: str) -> str:
    """The separator p is written with: "\\" for a Windows path, "/" for everything else (special:// included)."""
    return "\\" if "\\" in p and "/" not in p else "/"


def _dir_form(p: str) -> str:
    """p as a folder: xbmcvfs.exists only sees a folder when the path ends in a separator."""
    return p if p.endswith(("/", "\\")) else p + _sep(p)


def _child(folder: str, name: str) -> str:
    return folder.rstrip("/\\") + _sep(folder) + name


def _parent(p: str) -> str:
    """The folder p is in; "" when it has none."""
    trimmed = p.rstrip("/\\")
    cut = max(trimmed.rfind("/"), trimmed.rfind("\\"))
    return trimmed[:cut] if cut > 0 else ""


# ---- the file layer ----------------------------------------------------------------------------------


class KodiFS(FS):
    """core.fs.FS over xbmcvfs."""

    def exists(self, p: str) -> bool:
        if not p:
            return False
        return bool(xbmcvfs.exists(p)) or bool(xbmcvfs.exists(_dir_form(p)))

    def isdir(self, p: str) -> bool:
        return bool(p) and bool(xbmcvfs.exists(_dir_form(p)))

    def listdir(self, p: str) -> Tuple[List[str], List[str]]:
        if not self.isdir(p):
            return [], []
        dirs, files = xbmcvfs.listdir(_dir_form(p))
        return sorted(dirs), sorted(files)

    def _check_readable(self, p: str) -> None:
        if self.isdir(p):
            raise IsADirectoryError(p)
        if not xbmcvfs.exists(p):  # a missing file would read as b"" below
            raise FileNotFoundError(p)

    def read_bytes(self, p: str) -> bytes:
        self._check_readable(p)
        handle = xbmcvfs.File(p, "rb")
        try:
            expected = handle.size()
            data = handle.readBytes()  # a bytearray, returned as it is: a bytes() copy would double a large file
        finally:
            handle.close()
        if len(data) < expected:  # (a file that grew meanwhile, like the log, is not a short read)
            raise OSError("read %d of %d bytes of %s" % (len(data), expected, p))
        return data

    def iter_chunks(self, p: str, size: int = CHUNK) -> Iterator[bytes]:
        self._check_readable(p)
        handle = xbmcvfs.File(p, "rb")
        try:
            expected = handle.size()
            done = 0
            while True:
                chunk = handle.readBytes(size)
                if not chunk:
                    break
                done += len(chunk)
                yield chunk
        finally:
            handle.close()
        if done < expected:
            raise OSError("read %d of %d bytes of %s" % (done, expected, p))

    def write_bytes(self, p: str, data: bytes) -> None:
        parent = _parent(p)
        if parent:
            self.makedirs(parent)
        handle = xbmcvfs.File(p, "wb")
        try:
            # Nothing to write: opening for writing already made the file empty, and File.write may say False
            # for zero bytes.
            accepted = handle.write(data if isinstance(data, bytearray) else bytearray(data)) if data else True
        finally:
            handle.close()
        if not accepted:
            raise OSError("could not write %s" % p)
        if not data and not xbmcvfs.exists(p):
            raise OSError("could not create %s" % p)
        stored = xbmcvfs.Stat(p).st_size()
        if stored != len(data) and not self._reads_back(p, len(data)):
            raise OSError("wrote %d of %d bytes to %s" % (stored, len(data), p))

    def _reads_back(self, p: str, size: int) -> bool:
        """True when p reads back as size bytes. The second opinion when Stat disagrees: on tvOS a userdata/*.xml kept
        in NSUserDefaults can report size 0 whatever it holds."""
        try:
            return len(self.read_bytes(p)) == size
        except OSError:
            return False

    def delete(self, p: str) -> bool:
        if self.isdir(p):
            return False
        if not xbmcvfs.exists(p):
            return True  # xbmcvfs.delete says False for a path that is not there
        return self._remove_file(p)

    def _remove_file(self, p: str) -> bool:
        return bool(xbmcvfs.delete(p)) or not self.exists(p)

    def rmtree(self, p: str) -> List[str]:
        if self._is_link(p):  # the link goes, never what it points to
            return [] if self._remove_file(p) else [p]
        if not self.isdir(p):
            return [] if self.delete(p) else [p]
        failed = []  # type: List[str]
        dirs, files = self.listdir(p)
        for name in files:
            child = _child(p, name)
            if not self._remove_file(child):
                failed.append(child)
        for name in dirs:
            failed.extend(self.rmtree(_child(p, name)))
        if not failed:  # a folder that still holds a stuck file cannot go either, and is not worth listing
            xbmcvfs.rmdir(_dir_form(p), force=True)
            if self.isdir(p):
                failed.append(p)
        return failed

    @staticmethod
    def _is_link(p: str) -> bool:
        """True for a symlink. xbmcvfs cannot tell, so this looks at the real path (only to tell, never to touch)."""
        try:
            return os.path.islink(xbmcvfs.translatePath(p).rstrip("/\\"))
        except (OSError, ValueError):
            return False

    def makedirs(self, p: str) -> None:
        if not p:
            raise OSError("no folder to create")
        if self.isdir(p):
            return
        xbmcvfs.mkdirs(p)
        if not self.isdir(p):
            raise OSError("could not create the folder %s" % p)

    def size(self, p: str) -> int:
        if not p or self.isdir(p) or not xbmcvfs.exists(p):
            return 0
        return int(xbmcvfs.Stat(p).st_size())


# ---- questions about Kodi ----------------------------------------------------------------------------

# (xbmc condition, platform name) in the order they are asked: tvOS and iOS also answer for the OSX family,
# Android also for Linux.
_PLATFORMS = (
    ("TVOS", "tvos"),
    ("IOS", "ios"),
    ("OSX", "osx"),
    ("Android", "android"),
    ("Linux", "linux"),
    ("Windows", "windows"),
    ("UWP", "windows"),
)


REPO_ALARM = "vagval.repos"
NEVER_CHECK = 2  # Kodi's "Never check for updates"


def wants_addon_updates() -> bool:
    """False when Kodi is set to never check for addon updates (the builtin below would check anyway)."""
    result = _rpc("Settings.GetSettingValue", {"setting": "general.addonupdates"}).get("result")
    return not (isinstance(result, dict) and result.get("value") == NEVER_CHECK)


def check_repositories() -> None:
    """Kodi looks for new addon versions now, silently, and installs or tells as it is set to."""
    xbmc.executebuiltin("UpdateAddonRepos")


def check_repositories_every(every: datetime.timedelta) -> None:
    """The same check again and again while Kodi is open, from Kodi's own timer: nothing of the wizard keeps
    running. Kodi forgets the timer when it closes."""
    xbmc.executebuiltin("AlarmClock(%s,UpdateAddonRepos,%s,silent,loop)" % (REPO_ALARM, every))


def stop_checking_repositories() -> None:
    xbmc.executebuiltin("CancelAlarm(%s,silent)" % REPO_ALARM)


def detect_platform() -> str:
    """"tvos", "ios", "osx", "android", "linux" or "windows"; "linux" when Kodi answers none of them."""
    for condition, platform in _PLATFORMS:
        if xbmc.getCondVisibility("System.Platform." + condition):
            return platform
    return "linux"


_RESTARTED_BY_SYSTEMD = ("libreelec", "coreelec")  # systems that start Kodi again once it closes


def kodi_restarts_itself(platform: Optional[str] = None) -> bool:
    """True on LibreELEC and CoreELEC, where systemd starts Kodi again once it closes, so the user need not open it
    again; told from other Linux by /etc/os-release (read only on Linux). platform: detect_platform()'s, when known."""
    platform = detect_platform() if platform is None else platform
    return platform == "linux" and help_platform(platform, read_os_release()) in _RESTARTED_BY_SYSTEMD


def kodi_version() -> str:
    """Kodi's internal xbmc.addon version, e.g. "21.0.0" (Kodi 21 "Omega")."""
    return xbmcaddon.Addon("xbmc.addon").getAddonInfo("version")


def home_path() -> str:
    return xbmcvfs.translatePath("special://home/")


def temp_path() -> str:
    return xbmcvfs.translatePath("special://temp/")


def log_path() -> str:
    return xbmcvfs.translatePath("special://logpath/kodi.log")


def free_bytes(path: str) -> int:
    return shutil.disk_usage(path).free


def certifi_path() -> Optional[str]:
    """The certifi CA bundle (script.module.certifi), or None when it is not there."""
    try:
        import certifi

        return certifi.where()
    except (ImportError, OSError):
        return None


def make_kodi_opener(timeout: Optional[float] = None) -> Opener:
    """The wizard's opener (download.make_opener with the certifi bundle). timeout: seconds without a byte before a
    request fails; None keeps download's default."""
    if timeout is None:
        return make_opener(certifi_path())
    return make_opener(certifi_path(), timeout=timeout)


def force_close() -> None:
    """End Kodi's process now, without its normal shutdown (which would rewrite settings over a fresh install)."""
    os._exit(1)


# ---- the platform ops --------------------------------------------------------------------------------

_POLL_S = 0.5  # how often to look at Kodi while waiting
_DIALOG_WINDOW_S = 10.0  # how long a "yes/no" question from Kodi is looked for (and answered with Yes)
_DIALOG_CLOSE_S = 5.0  # how long a confirmed question gets to go away
_DIALOG = "Window.IsActive(yesnodialog)"
_CONFIRM = "SendClick(yesnodialog,11)"  # button 11 of the yes/no dialog is "Yes"
_SKIN_SETTING = "lookandfeel.skin"
# What ask_restore adds, as the wizard's own restore question says it (strings.po 30061, and 30053 wherever Kodi does
# not start again by itself: kodi_restarts_itself).
_CLOSES_ITSELF = "Kodi will close by itself when it finishes."
_REOPEN = "Open Kodi again to finish."
# How Addons.GetAddons is asked which addons Kodi can install: "all" (installed and offered), else, for a Kodi that
# does not take "all", only those not installed.
_GETADDONS_ASKS = ({"installed": "all", "properties": ["installed"]}, {"installed": False})


_last_warning = [""]  # the last JSON-RPC warning logged, so a poll that gets the same answer logs it once


def _warn(message: str) -> None:
    if message != _last_warning[0]:
        _last_warning[0] = message
        xbmc.log("[%s] %s" % (ADDON_ID, message), xbmc.LOGWARNING)


def _rpc(method: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """One JSON-RPC call; the reply as a dict ({} when Kodi's answer is not JSON).

    A reply that is not JSON, or that carries an error, is logged as a warning (once while it repeats): on a device
    that is the trace of what Kodi answered.
    """
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    raw = xbmc.executeJSONRPC(json.dumps(request))
    try:
        reply = json.loads(raw)
    except (TypeError, ValueError):
        reply = None
    if not isinstance(reply, dict):
        _warn("JSON-RPC %s %s: the reply is not JSON: %.300r" % (method, json.dumps(params), raw))
        return {}
    if "error" in reply:
        _warn("JSON-RPC %s %s: %s" % (method, json.dumps(params), json.dumps(reply["error"])))
    return reply


def _accepted(reply: Dict[str, Any]) -> bool:
    return "result" in reply and "error" not in reply


class KodiPlatformOps(PresetOps):
    """core.presetrun.PresetOps (and so core.firstrun.KodiOps) over Kodi's builtins, JSON-RPC and xbmcaddon."""

    def __init__(self) -> None:
        self.platform = detect_platform()
        self._monitor = xbmc.Monitor()
        self._list_kinds = None  # type: Optional[Dict[str, Tuple[str, Optional[str]]]]

    def has_addon(self, addon_id: str) -> bool:
        # Kodi knows the addon (enabled or not) when GetAddonDetails answers; System.HasAddon treats a disabled
        # addon differently from one Kodi version to the next.
        return _accepted(_rpc("Addons.GetAddonDetails", {"addonid": addon_id, "properties": ["enabled"]}))

    def install_addon(self, addon_id: str, timeout_s: int) -> bool:
        if self.has_addon(addon_id):
            return True
        if self._monitor.abortRequested():
            return False
        xbmc.executebuiltin("InstallAddon(%s)" % addon_id)
        waited = 0.0
        while True:
            if self.has_addon(addon_id):
                return True
            if waited < _DIALOG_WINDOW_S and self._question_is_up():
                xbmc.executebuiltin(_CONFIRM)  # Kodi asks before it installs the addon's dependencies
            if waited >= timeout_s:
                return False
            if self._monitor.waitForAbort(_POLL_S):  # Kodi is shutting down
                return False
            waited += _POLL_S

    def installable_ids(self) -> Optional[Set[str]]:
        """Addons.GetAddons with installed "all" (what is installed and what Kodi's repositories offer), or, where a
        Kodi does not take "all", installed false (only what they offer). None when neither gives a list of addons."""
        for params in _GETADDONS_ASKS:
            result = _rpc("Addons.GetAddons", params).get("result")
            rows = result.get("addons") if isinstance(result, dict) else None
            if isinstance(rows, list):
                ids = {row["addonid"].lower() for row in rows
                       if isinstance(row, dict) and isinstance(row.get("addonid"), str)}  # fmt: skip
                if ids:
                    return ids
        return None

    def is_enabled(self, addon_id: str) -> bool:
        reply = _rpc("Addons.GetAddonDetails", {"addonid": addon_id, "properties": ["enabled"]})
        result = reply.get("result")
        addon = result.get("addon") if isinstance(result, dict) else None
        return isinstance(addon, dict) and addon.get("enabled") is True

    def set_enabled(self, addon_id: str, enabled: bool) -> bool:
        return _accepted(_rpc("Addons.SetAddonEnabled", {"addonid": addon_id, "enabled": enabled}))

    def refresh_repos(self) -> None:
        xbmc.executebuiltin("UpdateAddonRepos")
        xbmc.executebuiltin("UpdateLocalAddons")

    def current_skin(self) -> str:
        return xbmc.getSkinDir()

    def set_skin(self, skin: str) -> bool:
        if self.current_skin() == skin:
            return True
        if not _accepted(_rpc("Settings.SetSettingValue", {"setting": _SKIN_SETTING, "value": skin})):
            return False
        # Kodi switches at once and then asks "keep this skin?"; unanswered for 10 s it goes back to the old one.
        waited = 0.0
        while waited < _DIALOG_WINDOW_S:
            if self._question_is_up():
                xbmc.executebuiltin(_CONFIRM)
                self._wait_until_no_question()
                break
            if self._monitor.waitForAbort(_POLL_S):
                return False
            waited += _POLL_S
        return self.current_skin() == skin

    def ask_restore(self, build_name: str) -> bool:
        if build_name == FULL_RESET_NAME:
            what = "The FULL reset didn't finish."
        else:
            what = "The install of %s didn't finish." % build_name
        message = "%s[CR]Restore the backup made before it?[CR]%s" % (what, _CLOSES_ITSELF)
        if not kodi_restarts_itself(self.platform):
            message += " " + _REOPEN
        return bool(xbmcgui.Dialog().yesno(WIZARD_TITLE, message))

    def show_summary(self, title: str, lines: List[str]) -> None:
        xbmcgui.Dialog().ok(title, "[CR]".join(lines))

    def aborting(self) -> bool:
        return bool(self._monitor.abortRequested())

    # ---- presets ----

    def set_kodi_setting(self, setting_id: str, value: str) -> bool:
        reply = _rpc("Settings.GetSettingValue", {"setting": setting_id})
        result = reply.get("result")
        if not isinstance(result, dict) or "value" not in result:  # a setting this Kodi does not have
            return False
        try:
            if isinstance(result["value"], list):
                delimiter, element_type = self._list_kind(setting_id)
                coerced = coerce_setting_value(result["value"], value, delimiter, element_type)
            else:
                coerced = coerce_setting_value(result["value"], value)
        except ValueError:  # never send Kodi a value of the wrong kind
            return False
        # Kodi answers true when it took the value and false when it refused it (out of range, not an option, ...)
        return _rpc("Settings.SetSettingValue", {"setting": setting_id, "value": coerced}).get("result") is True

    def _list_kind(self, setting_id: str) -> Tuple[str, Optional[str]]:
        """(delimiter, element type) Kodi has for a list setting; (",", None) when it does not say."""
        if self._list_kinds is None:
            self._list_kinds = {}
            result = _rpc("Settings.GetSettings", {"level": "expert"}).get("result")
            rows = result.get("settings") if isinstance(result, dict) else None
            for row in rows if isinstance(rows, list) else []:
                if isinstance(row, dict) and row.get("type") == "list" and isinstance(row.get("id"), str):
                    definition = row.get("definition")
                    kind = definition.get("type") if isinstance(definition, dict) else None
                    self._list_kinds[row["id"]] = (str(row.get("delimiter") or ","), kind if isinstance(kind, str) else None)
        return self._list_kinds.get(setting_id, (",", None))

    def set_addon_setting(self, addon_id: str, setting_id: str, value: str) -> bool:
        try:
            addon = xbmcaddon.Addon(addon_id)
            addon.setSetting(setting_id, value)
            return bool(addon.getSetting(setting_id) == value)
        except RuntimeError:  # Kodi's answer for an addon it does not know
            return False

    def set_skin_setting(self, setting_id: str, value: Union[str, bool]) -> None:
        if value is True:
            xbmc.executebuiltin("Skin.SetBool(%s)" % setting_id)
        elif value is False:
            xbmc.executebuiltin("Skin.Reset(%s)" % setting_id)
        else:
            quoted = str(value).replace("\\", "\\\\").replace('"', '\\"')
            xbmc.executebuiltin('Skin.SetString(%s,"%s")' % (setting_id, quoted))

    def wait(self, seconds: float) -> bool:
        return bool(self._monitor.waitForAbort(seconds))

    # ---- waiting ----

    def _question_is_up(self) -> bool:
        return bool(xbmc.getCondVisibility(_DIALOG))

    def _wait_until_no_question(self) -> None:
        waited = 0.0
        while waited < _DIALOG_CLOSE_S and self._question_is_up():
            if self._monitor.waitForAbort(_POLL_S):
                return
            waited += _POLL_S


# ---- the small questions the screens ask -------------------------------------------------------------


def lookup_host(name: str) -> None:
    """Resolve name through the system resolver; raises OSError (socket.gaierror) when it does not resolve."""
    socket.gethostbyname(name)


def read_os_release() -> str:
    """/etc/os-release ("" when it cannot be read): it tells LibreELEC and CoreELEC from other Linux."""
    try:
        return KodiFS().read_bytes("/etc/os-release").decode("utf-8", "replace")
    except OSError:
        return ""


def ui_language() -> str:
    """Kodi's language as a lower-case two-letter code, "en" when Kodi does not say."""
    return (xbmc.getLanguage(xbmc.ISO_639_1) or "").strip().lower() or "en"
