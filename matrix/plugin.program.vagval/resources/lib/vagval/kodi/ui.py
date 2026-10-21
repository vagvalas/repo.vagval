"""The wizard's UI layer: its strings, list items and dialogs, the catalog and keepmap as the screens load them, the
install environment and the progress dialog the installer runs in, and how an install outcome is told to the user.

An install or a restore that goes through closes Kodi at once, with no dialog after it: Kodi must not run on (and
write its settings over the new files) while the user reads one. The question before it says so (closing_note).

Every text the user reads comes from resources/language/resource.language.en_gb/strings.po; S holds the ids. The
fields in a string ({name}, {version}, ...) are filled with str.format.
"""

import datetime
import os
import re
import traceback
from typing import Any, Callable, List, Optional, Tuple, TypeVar, Union
from urllib.parse import urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from vagval import ADDON_ID, CATALOG_URL, KEEPMAP_URL
from vagval.core.apply import KeepOptions
from vagval.core.catalog import BuildEntry, parse_catalog
from vagval.core.download import DownloadError, Opener, fetch_bytes
from vagval.core.installer import NOW_FORMAT, InstallEnv, InstallOutcome, InstallUI
from vagval.core.keepmap import KeepMap
from vagval.core.keepmap import load_keepmap as parse_keepmap
from vagval.core.record import WizardPaths
from vagval.kodi import env as kodi
from vagval.kodi.env import KodiFS

_T = TypeVar("_T")

# resources/ of the addon: this file is resources/lib/vagval/kodi/ui.py
_RESOURCES = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
BUNDLED_KEEPMAP = os.path.join(_RESOURCES, "keepmap.json")

CR = "[CR]"  # a line break in a Kodi dialog
DETAIL_LINES = 10  # the lines of a cause shown under a message; the rest are counted
MB = 1024 * 1024
_REOPEN_PLATFORMS = ("tvos", "ios")  # Kodi cannot restart itself there: the user opens it again


class S:
    """The ids of the strings in strings.po."""

    TITLE = 30000
    SAVE_DATA = 30001
    # home
    FINISH_SETUP = 30020
    CURRENT_BUILD = 30021
    NO_BUILD = 30022
    UPDATE_AVAILABLE = 30023
    BUILDS = 30024
    BACKUP_RESTORE = 30025
    MAINTENANCE = 30026
    ABOUT = 30027
    # builds
    UNREACHABLE = 30030
    NO_BUILDS_FOR = 30031
    NO_BUILDS_AT_ALL = 30032
    BUILD_ROW = 30033
    BUILD_GONE = 30034
    # build details
    DETAILS = 30040
    WHATS_NEW = 30041
    FRESH_INSTALL = 30042
    UPDATE_INSTALL = 30043
    NAME_VERSION = 30044
    NO_NOTES = 30045
    # install
    CONFIRM_FRESH = 30050
    CONFIRM_UPDATE = 30051
    REOPEN = 30053
    NO_ROOM_FOR_BACKUP = 30054
    DOWNLOADING = 30055
    CHECKING = 30056
    BACKING_UP = 30057
    INSTALLING = 30058
    AND_MORE = 30060
    CLOSES_ITSELF = 30061
    KEPT = 30062
    KEPT_NOTHING = 30063
    KEPT_LOGINS = 30064
    KEPT_FAVOURITES = 30065
    KEPT_SOURCES = 30066
    KEPT_ADVANCEDSETTINGS = 30067
    AND = 30068
    # why an install or a restore failed
    UNFINISHED_INSTALL = 30070
    WRONG_KODI = 30071
    NO_SPACE = 30072
    CANCELLED = 30073
    DOWNLOAD_NETWORK = 30074
    DOWNLOAD_DAMAGED = 30075
    DOWNLOAD_HTTP = 30076
    DOWNLOAD_INSECURE = 30077
    DOWNLOAD_NOT_SAVED = 30078
    DOWNLOAD_OTHER = 30079
    INVALID_BUILD = 30080
    BACKUP_FAILED = 30081
    LOGINS_UNREADABLE = 30082
    LOGINS_UNREADABLE_ANY = 30083
    SAVE_FAILED = 30084
    APPLY_FAILED_RESTORED = 30085
    APPLY_FAILED_BACKUP = 30086
    APPLY_FAILED_NO_BACKUP = 30087
    INVALID_BACKUP = 30088
    RESTORE_FAILED = 30089
    FAILED_OTHER = 30090
    UNEXPECTED = 30091
    # maintenance
    CLEAR_CACHE = 30100
    CLEAR_PACKAGES = 30101
    CLEAR_THUMBNAILS = 30102
    VIEW_LOG = 30103
    COPY_LOG = 30104
    FREED = 30105
    THUMBNAILS_CLOSE = 30106
    COPY_LOG_TO = 30107
    LOG_COPIED = 30108
    LOG_MISSING = 30109
    KODI_LOG = 30110
    LOG_NOT_COPIED = 30111
    SETUP_RUNNING = 30112
    NOTHING_TO_FINISH = 30113
    FINISHING = 30114
    BUSY = 30115
    # backup / restore
    BACKUP_NOW = 30120
    BACKUP_ROW = 30121
    CONFIRM_RESTORE = 30122
    BACKUP_SAVED = 30123
    BACKUP_NOT_MADE = 30124
    BACKUP_GONE = 30125
    # about
    ABOUT_WIZARD = 30140
    ABOUT_KODI = 30141
    ABOUT_SOURCE = 30142
    # startup service
    UPDATE_NOTICE = 30150


# ---- strings and the log ---------------------------------------------------------------------------


def _addon() -> Any:
    return xbmcaddon.Addon(ADDON_ID)


def log(message: str, level: int = xbmc.LOGINFO) -> None:
    xbmc.log("[%s] %s" % (ADDON_ID, message), level)


def text(string_id: int, **fields: Any) -> str:
    """The string string_id of strings.po, with its {fields} filled in."""
    value = _addon().getLocalizedString(string_id)
    if not value:
        log("string %d is missing from strings.po" % string_id, xbmc.LOGWARNING)
    return value.format(**fields) if fields else value


def describe(exc: BaseException) -> str:
    """A short cause for the user and the log: "OSError: ...", with a download's own detail."""
    out = "%s: %s" % (type(exc).__name__, exc)
    detail = getattr(exc, "detail", "") if isinstance(exc, DownloadError) else ""
    return "%s (%s)" % (out, detail) if detail else out


# ---- dialogs ---------------------------------------------------------------------------------------


def ok(message: str) -> None:
    xbmcgui.Dialog().ok(text(S.TITLE), message)


def yesno(message: str) -> bool:
    return bool(xbmcgui.Dialog().yesno(text(S.TITLE), message))


def notify(message: str) -> None:
    icon = _addon().getAddonInfo("icon") or xbmcgui.NOTIFICATION_INFO
    xbmcgui.Dialog().notification(text(S.TITLE), message, icon, 5000)


def log_exception(what: str) -> None:
    """Log the exception being handled, with its traceback; call it inside the except block."""
    log("%s failed:\n%s" % (what, traceback.format_exc()), xbmc.LOGERROR)


def show_unexpected(what: str) -> None:
    """Something the code did not expect went wrong: the traceback goes to the Kodi log, the user gets one line.
    Call it inside the except block."""
    log_exception(what)
    ok(text(S.UNEXPECTED))


def with_detail(message: str, detail: Union[str, List[str]]) -> str:
    """message, then the lines of detail under it: the first DETAIL_LINES, then how many more there are."""
    lines = detail.splitlines() if isinstance(detail, str) else list(detail)
    lines = [line for line in lines if line.strip()]
    if len(lines) > DETAIL_LINES:
        lines = lines[:DETAIL_LINES] + [text(S.AND_MORE, count=len(lines) - DETAIL_LINES)]
    return CR.join([message] + lines)


def close_kodi(message: str, detail: str = "") -> None:
    """Tell the user Kodi closes now (on tvOS and iOS: and that they must open it again), then close it."""
    if kodi.detect_platform() in _REOPEN_PLATFORMS:
        message += " " + text(S.REOPEN)
    ok(with_detail(message, detail))
    kodi.force_close()


def closing_note() -> str:
    """What an install or restore question adds: Kodi closes by itself at the end (on tvOS and iOS: and the user
    opens it again)."""
    note = text(S.CLOSES_ITSELF)
    if kodi.detect_platform() in _REOPEN_PLATFORMS:
        note += " " + text(S.REOPEN)
    return note


def with_closing_note(question: str) -> str:
    return question + CR + closing_note()


def close_kodi_now() -> None:
    """Close Kodi at once, with no dialog: the question before the install said it would. On tvOS and iOS it waits a
    second first, so what Kodi keeps in NSUserDefaults is written out."""
    if kodi.detect_platform() in _REOPEN_PLATFORMS:
        xbmc.Monitor().waitForAbort(1)
    kodi.force_close()


# ---- list items ------------------------------------------------------------------------------------


class Listing:
    """One screen: the directory items of plugin handle `handle`, each linking to base_url?action=...&..."""

    def __init__(self, base_url: str, handle: int) -> None:
        self.base_url = base_url
        self.handle = handle

    def url(self, action: str, **params: str) -> str:
        query = [("action", action)] + sorted((key, str(value)) for key, value in params.items())
        return "%s?%s" % (self.base_url, urlencode(query))

    def add(
        self, label: str, action: str = "noop", folder: bool = False, art: Optional[dict] = None, plot: str = "",
        **params: str
    ) -> None:  # fmt: skip
        """An item; "noop" (the default) is an item that only shows something."""
        item = xbmcgui.ListItem(label=label, offscreen=True)
        if art:
            item.setArt(art)
        if plot:
            item.getVideoInfoTag().setPlot(plot)
        xbmcplugin.addDirectoryItem(handle=self.handle, url=self.url(action, **params), listitem=item, isFolder=folder)


# ---- the catalog, the keepmap, the settings ---------------------------------------------------------


def catalog_url() -> str:
    return _addon().getSetting("catalog_url").strip() or CATALOG_URL


def load_catalog(opener: Opener) -> Tuple[List[BuildEntry], str]:
    """(the usable catalog entries, "") or ([], the message to show). Never raises: offline, a server error, a
    document that is not a catalog all come back as the message. Entries the catalog has wrong are logged."""
    url = catalog_url()
    try:
        entries, problems = parse_catalog(fetch_bytes(url, opener))
    except Exception as exc:
        log("cannot load the build list %s: %s" % (url, describe(exc)), xbmc.LOGWARNING)
        return [], text(S.UNREACHABLE)
    for problem in problems:
        log("build list entry left out: %s" % problem, xbmc.LOGWARNING)
    return entries, ""


def bundled_keepmap() -> KeepMap:
    """The keepmap shipped with the wizard (resources/keepmap.json)."""
    return parse_keepmap(KodiFS().read_bytes(BUNDLED_KEEPMAP))


def load_keepmap(opener: Opener) -> KeepMap:
    """The published keepmap when it can be fetched and is valid, else the bundled one."""
    try:
        return parse_keepmap(fetch_bytes(KEEPMAP_URL, opener))
    except Exception as exc:
        log("using the bundled keepmap: %s" % describe(exc), xbmc.LOGINFO)
    return bundled_keepmap()


def _flag(setting_id: str, default: bool) -> bool:
    value = _addon().getSetting(setting_id).strip().lower()
    return default if value not in ("true", "false") else value == "true"


def keep_options() -> KeepOptions:
    """Save data, as the user set it (a setting Kodi does not answer for keeps its default)."""
    defaults = KeepOptions()
    return KeepOptions(
        logins=_flag("keep_logins", defaults.logins),
        favourites=_flag("keep_favourites", defaults.favourites),
        sources=_flag("keep_sources", defaults.sources),
        advancedsettings=_flag("keep_advancedsettings", defaults.advancedsettings),
    )


def kept_sentence(keep: KeepOptions) -> str:
    """The sentence the Update question ends with: what Save data keeps of the user's setup ("Your logins and
    favourites are kept."), or that nothing is kept."""
    things = [
        text(string_id)
        for kept, string_id in (
            (keep.logins, S.KEPT_LOGINS),
            (keep.favourites, S.KEPT_FAVOURITES),
            (keep.sources, S.KEPT_SOURCES),
            (keep.advancedsettings, S.KEPT_ADVANCEDSETTINGS),
        )
        if kept
    ]
    if not things:
        return text(S.KEPT_NOTHING)
    listed = things[0] if len(things) == 1 else text(S.AND, first=", ".join(things[:-1]), last=things[-1])
    return text(S.KEPT, things=listed)


# ---- folders and the install environment -----------------------------------------------------------


def _folder(path: str) -> str:
    return path.rstrip("/\\") or path


def home_folder() -> str:
    return _folder(kodi.home_path())


def temp_folder() -> str:
    return _folder(kodi.temp_path())


def wizard_paths() -> WizardPaths:
    return WizardPaths.from_home(home_folder())


def now_text() -> str:
    return datetime.datetime.now().strftime(NOW_FORMAT)


def wait(seconds: float) -> None:
    """The installer's pause between download retries; it ends early when Kodi shuts down."""
    xbmc.Monitor().waitForAbort(seconds)


def make_install_env(
    progress: InstallUI, opener: Optional[Opener] = None, km: Optional[KeepMap] = None
) -> InstallEnv:
    opener = opener if opener is not None else kodi.make_kodi_opener()
    return InstallEnv(
        fs=KodiFS(),
        paths=wizard_paths(),
        kodi_version=kodi.kodi_version(),
        free_bytes=lambda: kodi.free_bytes(kodi.home_path()),
        opener=opener,
        km=km if km is not None else load_keepmap(opener),
        ui=progress,
        now=now_text,
        sleep=wait,
    )


_STAGE_TEXT = {"download": S.DOWNLOADING, "check": S.CHECKING, "backup": S.BACKING_UP, "install": S.INSTALLING}


class ProgressUI(InstallUI):
    """The installer's UI over a DialogProgress; cancel is the dialog's Cancel, or Kodi shutting down."""

    def __init__(self, dialog: Any) -> None:
        self._dialog = dialog
        self._monitor = xbmc.Monitor()
        self._shown = None  # type: Optional[Tuple[str, int]]

    def progress(self, stage: str, percent: int) -> None:
        shown = (stage, max(0, min(100, int(percent))))
        if shown == self._shown:  # the download reports every chunk
            return
        self._shown = shown
        self._dialog.update(shown[1], text(_STAGE_TEXT.get(stage, S.INSTALLING)))

    def cancelled(self) -> bool:
        return bool(self._dialog.iscanceled()) or bool(self._monitor.abortRequested())

    def confirm_without_backup(self, need_mb: int, free_mb: int) -> bool:
        return yesno(text(S.NO_ROOM_FOR_BACKUP, need=need_mb, free=free_mb))


def with_progress(work: Callable[[ProgressUI], _T]) -> _T:
    """Run work(progress UI) with a progress dialog on screen; the dialog is closed whatever happens."""
    dialog = xbmcgui.DialogProgress()
    dialog.create(text(S.TITLE), "")
    try:
        return work(ProgressUI(dialog))
    finally:
        dialog.close()


# ---- telling an install or restore outcome ---------------------------------------------------------

_SENTENCES = {
    "unfinished_install": S.UNFINISHED_INSTALL,
    "kodi_version": S.WRONG_KODI,
    "no_space": S.NO_SPACE,
    "cancelled": S.CANCELLED,
    "invalid_build": S.INVALID_BUILD,
    "backup_failed": S.BACKUP_FAILED,
    "save_failed": S.SAVE_FAILED,
    "invalid_backup": S.INVALID_BACKUP,
    "apply_failed_restored": S.APPLY_FAILED_RESTORED,
}
_DOWNLOAD_SENTENCES = {
    "cancelled": S.CANCELLED,
    "network": S.DOWNLOAD_NETWORK,
    "checksum_mismatch": S.DOWNLOAD_DAMAGED,
    "size_mismatch": S.DOWNLOAD_DAMAGED,
    "insecure_url": S.DOWNLOAD_INSECURE,
    "write_failed": S.DOWNLOAD_NOT_SAVED,
}
_HTTP = re.compile(r"http_(\d+)\Z")
# The addon a login store belongs to: "<addon id>: ..." (a settings database), or a path into addon_data/<id>/.
_ADDON_ID = r"[A-Za-z0-9_][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)+"
_LEADING_ADDON = re.compile(r"(%s):" % _ADDON_ID)
_ADDON_DATA_PATH = re.compile(r"addon_data[/\\](%s)(?:[/\\]|$)" % _ADDON_ID)
CLOSES_KODI = ("apply_failed", "apply_failed_restored")  # the home was changed: Kodi must not run on with it


def _login_store_addon(detail: str) -> str:
    match = _LEADING_ADDON.match(detail.strip()) or _ADDON_DATA_PATH.search(detail)
    return match.group(1) if match else ""


def reason_sentence(outcome: InstallOutcome, restoring: bool = False) -> str:
    """The plain-English sentence for why outcome failed (installer.py's module docstring lists the reasons)."""
    reason = outcome.reason
    if reason in _SENTENCES:
        return text(_SENTENCES[reason])
    if reason.startswith("download:"):
        why = reason[len("download:"):]
        if why in _DOWNLOAD_SENTENCES:
            return text(_DOWNLOAD_SENTENCES[why])
        http = _HTTP.match(why)
        return text(S.DOWNLOAD_HTTP, status=http.group(1)) if http else text(S.DOWNLOAD_OTHER, why=why)
    if reason == "logins_unreadable":
        addon = _login_store_addon(outcome.detail)
        return text(S.LOGINS_UNREADABLE, addon=addon) if addon else text(S.LOGINS_UNREADABLE_ANY)
    if reason == "apply_failed":
        if restoring:
            return text(S.RESTORE_FAILED)
        return text(S.APPLY_FAILED_BACKUP if outcome.backup else S.APPLY_FAILED_NO_BACKUP)
    return text(S.FAILED_OTHER, reason=reason)


def log_outcome(outcome: InstallOutcome, what: str) -> None:
    """Write a finished install's (or restore's) warnings to the Kodi log: outcome.detail and the files apply could
    not remove at LOGWARNING, the databases it emptied in place (an expected Windows lock) at LOGINFO."""
    for line in outcome.detail.splitlines():
        if line.strip():
            log("%s: %s" % (what, line), xbmc.LOGWARNING)
    if outcome.report is not None:
        for path in outcome.report.locked:
            log("%s: could not remove %s" % (what, path), xbmc.LOGWARNING)
        for path in outcome.report.emptied:
            log("%s: emptied %s in place (Kodi holds it open)" % (what, path), xbmc.LOGINFO)


def show_outcome(outcome: InstallOutcome, restoring: bool = False) -> None:
    """Tell the user how an install (or a restore, with restoring=True) ended.

    Done: its warnings go to the Kodi log and Kodi closes at once, with no dialog (see close_kodi_now). Failed: the
    reason's sentence with the cause under it; Kodi closes too when apply ran, since the home changed under it.
    """
    if outcome.ok:
        log_outcome(outcome, "restore" if restoring else "install")
        close_kodi_now()
    elif outcome.reason in CLOSES_KODI:
        close_kodi(reason_sentence(outcome, restoring), outcome.detail)
    else:
        ok(with_detail(reason_sentence(outcome, restoring), outcome.detail))
