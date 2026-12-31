"""The wizard's UI layer: its strings, list items and dialogs, the preset catalog, keepmap and DNS help as the screens
load them, the checklist (its labels, and its dialog with a round tick button on each row, in the wizard's own skin
file resources/skins/default/1080i/vagval-checklist.xml), the information dialog the questions before an install or
a FULL reset and a setup's result are told in (vagval-info.xml: a heading, a summary that fits, two columns of items
and one or two buttons), the install environment and the progress dialogs the installer and a preset's setup run in,
and how an install outcome and a setup's result are told to the user.

An install or a restore that goes through closes Kodi at once, with no dialog after it: Kodi must not run on (and
write its settings over the new files) while the user reads one. The question before it says so (closing_note), and
that the user opens Kodi again, except on LibreELEC and CoreELEC, where Kodi starts again by itself.

Every text the user reads comes from resources/language/resource.language.en_gb/strings.po; S holds the ids. The
fields in a string ({name}, {version}, ...) are filled with str.format.
"""

import contextlib
import datetime
import os
import re
import traceback
from abc import abstractmethod
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple, TypeVar, Union
from urllib.parse import urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from vagval import ADDON_ID, DNS_HELP_URL, KEEPMAP_URL, PRESETS_URL
from vagval.core.dns import DnsHelp, parse_dns_help
from vagval.core.download import DownloadError, Opener, fetch_bytes
from vagval.core.firstrun import MAX_ATTEMPTS
from vagval.core.installer import NOW_FORMAT, InstallEnv, InstallOutcome, InstallUI
from vagval.core.keepmap import KeepMap
from vagval.core.keepmap import load_keepmap as parse_keepmap
from vagval.core.presetrun import GAVE_UP, SetupResult, SetupUI
from vagval.core.presets import (
    PART_KODI,
    PART_LANGUAGE,
    PART_SKIN,
    PART_SUBTITLES,
    ChecklistRow,
    Preset,
    parse_presets,
)
from vagval.core.record import WizardPaths
from vagval.core.remote import load_document
from vagval.kodi import env as kodi
from vagval.kodi.env import KodiFS

_T = TypeVar("_T")

# resources/ of the addon: this file is resources/lib/vagval/kodi/ui.py
_RESOURCES = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
BUNDLED_KEEPMAP = os.path.join(_RESOURCES, "keepmap.json")
BUNDLED_PRESETS = os.path.join(_RESOURCES, "presets.json")
BUNDLED_DNS_HELP = os.path.join(_RESOURCES, "dns-help.json")

CR = "[CR]"  # a line break in a Kodi dialog
DETAIL_LINES = 10  # the lines of a cause shown under a message; the rest are counted
MB = 1024 * 1024
_USER_DEFAULTS_PLATFORMS = ("tvos", "ios")  # Kodi keeps some of its files in NSUserDefaults there
_BUSY_DIALOG = "busydialognocancel"  # Kodi's spinner without a Cancel button (Kodi 18 and later)


class S:
    """The ids of the strings in strings.po."""

    TITLE = 30000
    SETTINGS_CATEGORY = 30001
    PRESETS_URL_LABEL = 30006
    FINISH_SETUP = 30020
    BACKUP_RESTORE = 30025
    MAINTENANCE = 30026
    ABOUT = 30027
    UNREACHABLE = 30030
    NO_PRESETS_FOR = 30031
    NO_PRESETS_AT_ALL = 30032
    PRESET_GONE = 30034
    NAME_VERSION = 30044
    REOPEN = 30053
    CHECKING = 30056
    BACKING_UP = 30057
    INSTALLING = 30058
    AND_MORE = 30060
    CLOSES_ITSELF = 30061
    UNFINISHED_INSTALL = 30070
    WRONG_KODI = 30071
    NO_SPACE = 30072
    CANCELLED = 30073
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
    BACKUP_NOW = 30120
    BACKUP_ROW = 30121
    CONFIRM_RESTORE = 30122
    BACKUP_SAVED = 30123
    BACKUP_NOT_MADE = 30124
    BACKUP_GONE = 30125
    RESTORE = 30126
    DELETE = 30127
    CONFIRM_DELETE_BACKUP = 30128
    BACKUP_DELETED = 30129
    BACKUP_IN_USE = 30130
    ABOUT_WIZARD = 30140
    ABOUT_KODI = 30141
    ABOUT_SOURCE = 30142
    UPDATE_NOTICE = 30150
    PRESETS = 30200
    DNS_CHECK = 30201
    FULL_RESET = 30202
    PRESET_UPDATE = 30203
    INSTALLED_PRESET = 30204
    RETRY_FAILED = 30205
    CHECKLIST = 30220
    CATEGORY_ROW = 30221
    SKIN_ROW = 30222
    LANGUAGE_ROW = 30223
    SUBTITLES_ROW = 30224
    KODI_SETTINGS_ROW = 30225
    LAYOUT_ROW = 30226
    NOTHING_TICKED = 30227
    CAT_LIVE = 30230
    CAT_SERIES = 30231
    CAT_MOVIES = 30232
    CAT_SPORTS = 30233
    CAT_KIDS = 30234
    CAT_SUBTITLES = 30235
    CAT_TOOLS = 30236
    MODE = 30240
    MODE_ON_TOP = 30241
    MODE_SMART = 30242
    STEP_REPOSITORY = 30250
    STEP_REPLACE = 30251
    STEP_INSTALL = 30252
    STEP_SETTINGS = 30253
    STEP_SKIN = 30254
    STEP_LAYOUT = 30255
    STEP_LOGINS = 30256
    RESETTING = 30257
    READY = 30260
    PARTIAL = 30261
    SIGN_IN = 30266
    HINT_ROW = 30267
    NO_REPOSITORY = 30269
    OFFLINE = 30270
    SETUP_GAVE_UP = 30271
    FINISH_SETUP_FIRST = 30275
    SETUP_WAITS_OFFLINE = 30277
    CONFIRM_FULL_RESET_AGAIN = 30281
    FULL_RESET_BACKUP_Q = 30282
    MAKE_BACKUP = 30283
    NO_BACKUP = 30284
    CONFIRM_FULL_RESET_NO_BACKUP = 30285
    DNS_CHECKING = 30290
    DNS_OK = 30291
    DNS_PROVIDER = 30292
    DNS_FAILED = 30293
    DNS_AGAIN = 30294
    CONTINUE = 30300
    CANCEL = 30301
    CLOSE = 30302
    COL_REMOVED = 30303
    COL_STAYS = 30304
    COL_INSTALLS = 30305
    COL_SETTINGS = 30306
    COL_INSTALLED = 30307
    COL_FAILED = 30308
    HELPERS = 30309
    NONE = 30310
    SMART_HEADING = 30311
    SMART_SUMMARY = 30312
    ON_TOP_HEADING = 30313
    ON_TOP_SUMMARY = 30314
    ON_TOP_REPLACES_SUMMARY = 30315
    FULL_HEADING = 30316
    FULL_SUMMARY = 30317
    STAYS_WIZARD = 30318
    STAYS_DEVICE = 30319
    STAYS_SYSTEM = 30320
    OLD_ADDON = 30321
    RETRY_FAILED_BUTTON = 30322
    REPO_CHECK = 30330  # settings.xml
    REPO_CHECK_ON = 30331
    REPO_CHECK_OFF = 30332
    UPDATES = 30333  # settings.xml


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


def yesno(message: str, yeslabel: str = "", nolabel: str = "") -> bool:
    """A yes/no question; yeslabel and nolabel name the buttons when the default Yes / No would not say what they do."""
    if yeslabel or nolabel:
        return bool(xbmcgui.Dialog().yesno(text(S.TITLE), message, yeslabel=yeslabel, nolabel=nolabel))
    return bool(xbmcgui.Dialog().yesno(text(S.TITLE), message))


def notify(message: str) -> None:
    icon = _addon().getAddonInfo("icon") or xbmcgui.NOTIFICATION_INFO
    xbmcgui.Dialog().notification(text(S.TITLE), message, icon, 5000)


def log_exception(what: str, level: int = xbmc.LOGERROR) -> None:
    """Log the exception being handled, with its traceback; call it inside the except block."""
    log("%s failed:\n%s" % (what, traceback.format_exc()), level)


def show_unexpected(what: str) -> None:
    """Something the code did not expect went wrong: the traceback goes to the Kodi log, the user gets one line.
    Call it inside the except block."""
    log_exception(what)
    ok(text(S.UNEXPECTED))


def capped(items: List[str]) -> List[str]:
    """The first DETAIL_LINES items, then how many more there are (S.AND_MORE): a list shown to the user stays short
    enough for what follows it to be seen."""
    if len(items) <= DETAIL_LINES:
        return list(items)
    return list(items[:DETAIL_LINES]) + [text(S.AND_MORE, count=len(items) - DETAIL_LINES)]


def with_detail(message: str, detail: Union[str, List[str]]) -> str:
    """message, then the lines of detail under it: the first DETAIL_LINES, then how many more there are."""
    lines = detail.splitlines() if isinstance(detail, str) else list(detail)
    return CR.join([message] + capped([line for line in lines if line.strip()]))


def close_kodi(message: str, detail: str = "") -> None:
    """Tell the user Kodi closes now, and that they open it again (S.REOPEN; not on LibreELEC and CoreELEC, which
    start it again by themselves: kodi.kodi_restarts_itself), then close it."""
    if not kodi.kodi_restarts_itself():
        message += " " + text(S.REOPEN)
    ok(with_detail(message, detail))
    kodi.force_close()


def closing_note() -> str:
    """What an install or restore question adds: Kodi closes by itself at the end, and the user opens it again
    (S.REOPEN; not on LibreELEC and CoreELEC, which start it again by themselves)."""
    note = text(S.CLOSES_ITSELF)
    if not kodi.kodi_restarts_itself():
        note += " " + text(S.REOPEN)
    return note


def with_closing_note(question: str) -> str:
    return question + CR + closing_note()


@contextlib.contextmanager
def busy() -> Iterator[None]:
    """Kodi's busy dialog (with no Cancel) while the work inside runs, so a slow device does not look frozen; it is
    closed whatever happens, before anything after it opens."""
    xbmc.executebuiltin("ActivateWindow(%s)" % _BUSY_DIALOG)
    try:
        yield
    finally:
        xbmc.executebuiltin("Dialog.Close(%s)" % _BUSY_DIALOG)


def close_kodi_now() -> None:
    """Close Kodi at once, with no dialog: the question before the install said it would. On tvOS and iOS it waits a
    second first, so what Kodi keeps in NSUserDefaults is written out."""
    if kodi.detect_platform() in _USER_DEFAULTS_PLATFORMS:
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
        context_menu: Optional[List[Tuple[str, str]]] = None, **params: str
    ) -> None:  # fmt: skip
        """An item; "noop" (the default) is an item that only shows something. context_menu is (label, builtin) pairs
        for the item's context menu."""
        item = xbmcgui.ListItem(label=label, offscreen=True)
        if context_menu:
            item.addContextMenuItems(context_menu)
        if art:
            item.setArt(art)
        if plot:
            item.getVideoInfoTag().setPlot(plot)
        xbmcplugin.addDirectoryItem(handle=self.handle, url=self.url(action, **params), listitem=item, isFolder=folder)


# ---- the keepmap, the preset catalog and the DNS help -----------------------------------------------


def bundled_keepmap() -> KeepMap:
    """The keepmap shipped with the wizard (resources/keepmap.json)."""
    return parse_keepmap(KodiFS().read_bytes(BUNDLED_KEEPMAP))


def _cache_file(name: str) -> str:
    return os.path.join(wizard_paths().cache, name)


def load_keepmap(opener: Opener) -> KeepMap:
    """The published keepmap when it can be fetched and is valid (and then kept in the wizard's cache), else the copy
    fetched last time, else the bundled one (remote.load_document)."""
    return load_keepmap_and_fetch_error(opener)[0]


def load_keepmap_and_fetch_error(opener: Opener) -> Tuple[KeepMap, str]:
    """(keepmap, fetch_error): load_keepmap's keepmap, and remote.load_document's fetch_error ("" when the fetch
    worked; "network" means the device is offline)."""
    km, source, fetch_error = load_document(
        KodiFS(), lambda: fetch_bytes(KEEPMAP_URL, opener), parse_keepmap, _cache_file("keepmap.json"),
        BUNDLED_KEEPMAP,
    )  # fmt: skip
    if fetch_error:
        log("the keepmap could not be fetched (%s): using the %s one" % (fetch_error, source or "bundled"))
    return (km if km is not None else bundled_keepmap()), fetch_error  # the bundled one always parses; if not, say why


def repo_check_wanted() -> bool:
    """The repo_check setting (on by default): check the repositories when Kodi starts."""
    return _addon().getSetting("repo_check").strip().lower() != "false"


def set_repo_check(on: bool) -> None:
    _addon().setSetting("repo_check", "true" if on else "false")


def presets_url() -> str:
    """Where the preset catalog is: the hidden presets_url setting, else PRESETS_URL."""
    return _addon().getSetting("presets_url").strip() or PRESETS_URL


def load_presets(opener: Opener) -> Tuple[List[Preset], str, str]:
    """(presets, message, fetch_error): the catalog as remote.load_document finds it (fetched, then kept in the
    wizard's cache; else the cached copy; else the bundled resources/presets.json). message is what to tell the user
    when none of them could be read (S.UNREACHABLE), else "". fetch_error is load_document's: "network" means the
    device is offline. A fetch that failed and each preset left out of the catalog are logged at LOGWARNING."""
    problems = []  # type: List[str]  # those of the copy that was used

    def parse(data: bytes) -> List[Preset]:
        presets, found = parse_presets(data)
        problems[:] = found
        return presets

    presets, source, fetch_error = load_document(
        KodiFS(), lambda: fetch_bytes(presets_url(), opener), parse, _cache_file("presets.json"), BUNDLED_PRESETS
    )
    if fetch_error:
        log("the preset list could not be fetched (%s): %s" % (
            fetch_error, "using the %s copy" % source if source else "there is no other copy"), xbmc.LOGWARNING)
    for problem in problems:
        log("preset list (%s): %s" % (source, problem), xbmc.LOGWARNING)
    if presets is None:
        return [], text(S.UNREACHABLE), fetch_error
    return presets, "", fetch_error


def load_dns_help(opener: Opener) -> DnsHelp:
    """The DNS check's per-platform help: the published copy (DNS_HELP_URL) when it can be fetched and parses (then
    kept in the wizard's cache), else the copy fetched last time, else the bundled resources/dns-help.json
    (remote.load_document)."""
    doc, source, fetch_error = load_document(
        KodiFS(), lambda: fetch_bytes(DNS_HELP_URL, opener), parse_dns_help, _cache_file("dns-help.json"),
        BUNDLED_DNS_HELP,
    )  # fmt: skip
    if fetch_error:
        log("the DNS help could not be fetched (%s): using the %s copy" % (fetch_error, source or "bundled"))
    return doc if doc is not None else parse_dns_help(KodiFS().read_bytes(BUNDLED_DNS_HELP))  # it always parses


# ---- the checklist ---------------------------------------------------------------------------------

_CATEGORIES = {
    "live": S.CAT_LIVE, "series": S.CAT_SERIES, "movies": S.CAT_MOVIES, "sports": S.CAT_SPORTS, "kids": S.CAT_KIDS,
    "subtitles": S.CAT_SUBTITLES, "tools": S.CAT_TOOLS,
}  # fmt: skip
_SKIN_PREFIX = "skin."
_LANGUAGE_PREFIX = "resource.language."


def category_label(category: str) -> str:
    """A category as the user reads it: its S.CAT_* text for a known one, else the id capitalized."""
    known = _CATEGORIES.get(category)
    return text(known) if known is not None else category.capitalize()


def skin_name(skin_id: str) -> str:
    """skin.confluence -> Confluence."""
    name = skin_id[len(_SKIN_PREFIX):] if skin_id.startswith(_SKIN_PREFIX) else skin_id
    return name.capitalize()


def language_name(resource: str) -> str:
    """resource.language.el_gr -> el_gr."""
    return resource[len(_LANGUAGE_PREFIX):] if resource.startswith(_LANGUAGE_PREFIX) else resource


def checklist_labels(rows: List[ChecklistRow]) -> List[str]:
    """The checklist's lines for presets.checklist_rows: a category as a bold group header, its addons indented under
    it, then Skin, Language, Subtitles, Kodi settings and each addon layout."""
    labels = []  # type: List[str]
    for row in rows:
        if row.kind == "category":
            labels.append(text(S.CATEGORY_ROW, category=category_label(row.subject)))
        elif row.kind == "addon":
            labels.append("    " + row.subject)
        elif row.kind == PART_SKIN:
            labels.append(text(S.SKIN_ROW, name=skin_name(row.subject)))
        elif row.kind == PART_LANGUAGE:
            labels.append(text(S.LANGUAGE_ROW, name=language_name(row.subject)))
        elif row.kind == PART_SUBTITLES:
            labels.append(text(S.SUBTITLES_ROW))
        elif row.kind == PART_KODI:
            labels.append(text(S.KODI_SETTINGS_ROW, count=row.subject))
        else:  # a layout
            labels.append(text(S.LAYOUT_ROW, name=row.subject))
    return labels


def _addon_rows_end(kinds: List[str], first: int) -> int:
    """The end (exclusive) of the run of addon rows that starts at first."""
    end = first
    while end < len(kinds) and kinds[end] == "addon":
        end += 1
    return end


def toggle_checklist(states: List[bool], kinds: List[str], index: int) -> List[bool]:
    """The checklist's ticks after the user toggles row index (states is left as it is). kinds[i] is row i's
    ChecklistRow.kind. A category row sets every addon row of its group (the addon rows right after it, up to the next
    row that is not an addon) to its own new state; an addon row flips, and its category row becomes "an addon row of
    the group is ticked"; any other row flips alone."""
    new = list(states)
    new[index] = not states[index]
    if kinds[index] == "category":
        end = _addon_rows_end(kinds, index + 1)
        new[index + 1:end] = [new[index]] * (end - index - 1)
    elif kinds[index] == "addon":
        first = index
        while first > 0 and kinds[first - 1] == "addon":
            first -= 1
        if first > 0 and kinds[first - 1] == "category":
            new[first - 1] = any(new[first:_addon_rows_end(kinds, first)])
    return new


# The wizard's own dialogs: resources/skins/default/1080i/<xml> of this addon, their images in .../default/media/.
ADDON_FOLDER = os.path.dirname(_RESOURCES)
CHECKLIST_XML = "vagval-checklist.xml"
INFO_XML = "vagval-info.xml"
_HEADING_ID, _LIST_ID, _OK_ID, _CANCEL_ID = 1, 100, 201, 202  # the control ids in CHECKLIST_XML (INFO_XML: 1, 201, 202)
_SUMMARY_ID = 3  # INFO_XML's summary textbox
_COLUMN_IDS = ((111, 110), (121, 120))  # INFO_XML's (title label, list) of the left and the right column
_CLOSE_ACTIONS = (10, 92)  # ACTION_PREVIOUS_MENU, ACTION_NAV_BACK
_CHECKED = "checked"  # the ListItem property CHECKLIST_XML shows as a filled ("true") or an empty round button
FALLBACK_ITEMS = 5  # the items of a column Kodi's own dialog names when the information dialog does not work
_MORE_ITEMS = "\u2026 (+%d)"  # after them: how many more there are


def _checked_value(ticked: bool) -> str:
    return "true" if ticked else "false"


class _WizardDialog(xbmcgui.WindowXMLDialog):
    """A dialog in one of the wizard's own skin files, so it looks the same in every skin. Back and the Previous menu
    close it with result None.

    Kodi only logs an exception raised in onInit or onClick and leaves the dialog open, so they catch their own and
    call _fail: the traceback goes to the log, failed becomes True and the dialog closes (the caller then asks with
    one of Kodi's own dialogs)."""

    result = None  # type: Any
    failed = False
    _NAME = "dialog"  # for the log

    def _fail(self, where: str) -> None:
        """An exception in a callback (call it inside the except block): log it, mark the dialog failed, close it."""
        log_exception("the %s's %s" % (self._NAME, where))
        self.result = None
        self.failed = True
        self.close()

    def onAction(self, action: Any) -> None:
        if action.getId() in _CLOSE_ACTIONS:
            self.result = None
            self.close()


class ChecklistDialog(_WizardDialog):
    """The preset checklist (CHECKLIST_XML): one row per part with a round button on its right, filled when the row
    is ticked. A click on a row toggles it (toggle_checklist) in place; OK leaves the ticked rows' indices in result,
    Cancel, Back and the Previous menu leave None. Call set_rows before doModal."""

    result = None  # type: Optional[List[int]]
    _NAME = "checklist dialog"
    _heading = ""
    _kinds = ()  # type: Any
    _items = ()  # type: Any

    def set_rows(self, heading: str, labels: List[str], kinds: List[str], preselect: List[int]) -> None:
        """The heading and the rows (labels[i] of kind kinds[i]); the rows in preselect start ticked."""
        ticked = set(preselect)
        self._heading = heading
        self._kinds = list(kinds)
        self._items = []
        for index, label in enumerate(labels):
            item = xbmcgui.ListItem(label=label)  # not offscreen: its property changes while it is on screen
            item.setProperty(_CHECKED, _checked_value(index in ticked))
            self._items.append(item)
        self.result = None
        self.failed = False

    def onInit(self) -> None:
        try:
            self.getControl(_HEADING_ID).setLabel(self._heading)
            rows = self.getControl(_LIST_ID)
            rows.reset()  # onInit runs again when Kodi reloads the skin: the items keep their ticks
            rows.addItems(self._items)
            self.setFocusId(_LIST_ID)  # Kodi focused <defaultcontrol> before onInit, while the list was still empty
        except Exception:
            self._fail("onInit")

    def onClick(self, controlId: int) -> None:
        try:
            if controlId == _LIST_ID:
                self._toggle_selected()
            elif controlId == _OK_ID:
                self.result = [index for index, ticked in enumerate(self._states()) if ticked]
                self.close()
            elif controlId == _CANCEL_ID:
                self.result = None
                self.close()
        except Exception:
            self._fail("onClick")

    def _states(self) -> List[bool]:
        rows = self.getControl(_LIST_ID)
        return [rows.getListItem(index).getProperty(_CHECKED) == "true" for index in range(rows.size())]

    def _toggle_selected(self) -> None:
        """Toggle the selected row and set the property of each row that changed; the list is not rebuilt, so the
        focus stays where it is."""
        rows = self.getControl(_LIST_ID)
        index = rows.getSelectedPosition()
        old = self._states()
        if not 0 <= index < min(len(old), len(self._kinds)):
            return
        new = toggle_checklist(old, self._kinds, index)
        for row, (was, now) in enumerate(zip(old, new)):
            if was != now:
                rows.getListItem(row).setProperty(_CHECKED, _checked_value(now))


def _show_dialog(make: Callable[[], _WizardDialog], fill: Callable[[Any], None], what: str) -> Tuple[bool, Any]:
    """(worked, result): the result of the dialog make() returns, filled by fill(dialog) and shown; worked is False
    when it could not be made or shown (its traceback goes to the log at LOGWARNING, naming what) or failed in a
    callback (_WizardDialog.failed: logged there)."""
    try:
        dialog = make()
        fill(dialog)
        dialog.doModal()
        worked, result = not dialog.failed, dialog.result
        del dialog
    except Exception:
        log_exception(what, xbmc.LOGWARNING)
        return False, None
    return worked, result


def _checklist_dialog(
    heading: str, labels: List[str], kinds: List[str], preselect: List[int]
) -> Tuple[bool, Optional[List[int]]]:
    """(worked, result): ChecklistDialog's result, and False when it did not work (_show_dialog)."""
    return _show_dialog(lambda: ChecklistDialog(CHECKLIST_XML, ADDON_FOLDER, "default", "1080i"),
                        lambda dialog: dialog.set_rows(heading, labels, kinds, preselect), "the checklist dialog")


def choose_parts(heading: str, labels: List[str], kinds: List[str], preselect: List[int]) -> Optional[List[int]]:
    """The checklist: the indices of the rows the user leaves ticked (sorted), or None when they cancel it. It is
    ChecklistDialog; when that cannot be made or shown (its XML does not load, say) or fails while it is open, the
    traceback goes to the log and Kodi's own multiselect list asks instead."""
    worked, result = _checklist_dialog(heading, labels, kinds, preselect)
    if worked:
        return result
    log("the checklist dialog did not work: Kodi's list asks instead", xbmc.LOGWARNING)
    selected = xbmcgui.Dialog().multiselect(heading, labels, preselect=list(preselect))
    return None if selected is None else sorted(selected)


# ---- the information dialog ----------------------------------------------------------------------

Column = Tuple[str, List[str]]  # (title, items) of a column of the information dialog


class InfoDialog(_WizardDialog):
    """What a question or a result tells the user (INFO_XML), laid out so it fits: a heading, a summary of a few lines,
    two columns of items (a title and a list each; a column without a title is hidden) and one or two buttons. The
    first button leaves True in result, the second False, Back and the Previous menu None. Call set_content before
    doModal; show_info is the way to use it."""

    result = None  # type: Optional[bool]
    _NAME = "information dialog"
    _heading = _summary = _primary = _secondary = ""
    _columns = ()  # type: Any
    _focus_secondary = False

    def set_content(self, heading: str, summary: str, columns: List[Column], primary: str, secondary: str,
                    focus_secondary: bool) -> None:  # fmt: skip
        """The texts: columns are the left and the right one; secondary "" hides the second button. The second button
        has the focus when focus_secondary (a destructive question), else the first."""
        self._heading, self._summary, self._columns = heading, summary, list(columns)
        self._primary, self._secondary, self._focus_secondary = primary, secondary, focus_secondary
        self.result = None
        self.failed = False

    def onInit(self) -> None:
        try:
            self.getControl(_HEADING_ID).setLabel(self._heading)
            self.getControl(_SUMMARY_ID).setText(self._summary)
            for (title_id, list_id), (title, items) in zip(_COLUMN_IDS, self._columns):
                header, rows = self.getControl(title_id), self.getControl(list_id)
                rows.reset()  # onInit runs again when Kodi reloads the skin
                if title:
                    header.setLabel(title)
                    rows.addItems([xbmcgui.ListItem(label=item, offscreen=True) for item in items])
                else:
                    header.setVisible(False)
                    rows.setVisible(False)
            self.getControl(_OK_ID).setLabel(self._primary)
            second = self.getControl(_CANCEL_ID)
            if self._secondary:
                second.setLabel(self._secondary)
            else:
                second.setVisible(False)
            # Kodi focused <defaultcontrol> before onInit, while nothing was filled in
            self.setFocusId(_CANCEL_ID if self._secondary and self._focus_secondary else _OK_ID)
        except Exception:
            self._fail("onInit")

    def onClick(self, controlId: int) -> None:
        try:
            if controlId in (_OK_ID, _CANCEL_ID):
                self.result = controlId == _OK_ID
                self.close()
        except Exception:
            self._fail("onClick")


def _helper_count(item: str) -> int:
    """The count of an S.HELPERS line ("+ 7 helper addons (...)"); 0 for any other item."""
    before, _, after = text(S.HELPERS).partition("{count}")
    match = re.fullmatch(re.escape(before) + r"(\d+)" + re.escape(after), item)
    return int(match.group(1)) if match else 0


def _short_text(summary: str, columns: List[Column]) -> str:
    """What Kodi's own dialog says when the information dialog does not work: the summary, then one line per shown
    column, "<title>: <its first FALLBACK_ITEMS items>, … (+n)". n counts addons: a column that ends with an S.HELPERS
    line adds its helpers to n instead of counting the line as one item (a column short enough keeps the line)."""
    lines = [summary] if summary else []
    for title, items in columns:
        if not title:
            continue
        helpers = _helper_count(items[-1]) if items else 0
        named = items[:-1] if helpers else items
        if len(named) > FALLBACK_ITEMS:
            shown = named[:FALLBACK_ITEMS] + [_MORE_ITEMS % (len(named) - FALLBACK_ITEMS + helpers)]
        else:
            shown = items
        lines.append("%s: %s" % (title, ", ".join(shown)))
    return CR.join(lines)


def show_info(heading: str, summary: str, left_title: str, left_items: List[str], right_title: str,
              right_items: List[str], primary: str, secondary: Optional[str] = None,
              focus_secondary: bool = False) -> Optional[bool]:  # fmt: skip
    """Tell the user something in the information dialog (InfoDialog) and return their answer: True for the first
    button (primary), False for the second (secondary; None: there is only the first), None when they close it with
    Back. A column with an empty title is hidden; one with no items shows S.NONE. focus_secondary gives the second
    button the focus (a destructive question).

    When the dialog cannot be made or shown, or fails while it is open, the traceback goes to the log and Kodi's own
    yes/no (with a second button) or ok dialog says it in short (_short_text) instead; its answer counts the same."""
    columns = [(title, list(items) or [text(S.NONE)]) if title else ("", [])
               for title, items in ((left_title, left_items), (right_title, right_items))]  # fmt: skip
    worked, result = _show_dialog(
        lambda: InfoDialog(INFO_XML, ADDON_FOLDER, "default", "1080i"),
        lambda dialog: dialog.set_content(heading, summary, columns, primary, secondary or "", focus_secondary),
        "the information dialog",
    )  # fmt: skip
    if worked:
        return result
    log("the information dialog did not work: Kodi's own dialog tells it instead", xbmc.LOGWARNING)
    message = _short_text(summary, columns)
    if secondary:
        return bool(xbmcgui.Dialog().yesno(heading, message, yeslabel=primary, nolabel=secondary))
    xbmcgui.Dialog().ok(heading, message)
    return True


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
        temp=temp_folder(),
    )


_STAGE_TEXT = {"check": S.CHECKING, "backup": S.BACKING_UP, "reset": S.RESETTING, "install": S.INSTALLING}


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


def with_progress(work: Callable[[ProgressUI], _T]) -> _T:
    """Run work(progress UI) with a progress dialog on screen; the dialog is closed whatever happens."""
    dialog = xbmcgui.DialogProgress()
    dialog.create(text(S.TITLE), "")
    try:
        return work(ProgressUI(dialog))
    finally:
        dialog.close()


# ---- the progress of a preset's setup (Phase B) ---------------------------------------------------

_STEP_TEXT = {
    "repository": S.STEP_REPOSITORY, "replace": S.STEP_REPLACE, "install": S.STEP_INSTALL,
    "settings": S.STEP_SETTINGS, "skin": S.STEP_SKIN, "layout": S.STEP_LAYOUT, "logins": S.STEP_LOGINS,
}  # fmt: skip


def step_text(code: str, subject: str, done: int, total: int) -> str:
    """The line for a step of Phase B (presetrun.SetupUI.step). An install counts as step done + 1 of total, the
    one that runs now; a code this wizard does not know reads as "Installing…"."""
    name = skin_name(subject) if code == "skin" else subject
    return text(_STEP_TEXT.get(code, S.INSTALLING), name=name, done=done + 1, total=total)


class DialogSetupUI(SetupUI):
    """Phase B's steps in a Kodi progress dialog, opened at the first step (a setup with nothing to do shows none) and
    closed by close(). Neither ever raises (SetupUI.step's promise): what goes wrong is logged at LOGWARNING and the
    dialog dropped, so the next step opens a new one. That is how a dialog Kodi closed while it reloaded a skin (a
    RuntimeError) is dealt with."""

    def __init__(self) -> None:
        self._dialog = None  # type: Any

    @abstractmethod
    def _open(self) -> Any:
        """Create the dialog and show it."""

    @abstractmethod
    def _update(self, dialog: Any, percent: int, message: str) -> None:
        """Show percent and message in it."""

    def step(self, code: str, subject: str, done: int, total: int) -> None:
        try:
            percent = done * 100 // total if total > 0 else 0
            message = step_text(code, subject, done, total)
            if self._dialog is None:
                self._dialog = self._open()
            self._update(self._dialog, percent, message)
        except Exception as exc:
            log("the setup's progress dialog failed (%s): the next step opens a new one" % describe(exc),
                xbmc.LOGWARNING)  # fmt: skip
            self.close()

    def close(self) -> None:
        dialog, self._dialog = self._dialog, None
        if dialog is not None:
            try:
                dialog.close()
            except Exception as exc:
                log("the setup's progress dialog did not close: %s" % describe(exc), xbmc.LOGWARNING)


class ProgressSetupUI(DialogSetupUI):
    """Phase B in a DialogProgress, in front: the wizard is open (On top, a retry, Finish setup)."""

    def _open(self) -> Any:
        dialog = xbmcgui.DialogProgress()
        dialog.create(text(S.TITLE), "")
        return dialog

    def _update(self, dialog: Any, percent: int, message: str) -> None:
        dialog.update(percent, message)


class BackgroundSetupUI(DialogSetupUI):
    """Phase B in a DialogProgressBG, in a corner of the screen: the service at Kodi start."""

    def _open(self) -> Any:
        dialog = xbmcgui.DialogProgressBG()
        dialog.create(text(S.TITLE), "")
        return dialog

    def _update(self, dialog: Any, percent: int, message: str) -> None:
        dialog.update(percent, text(S.TITLE), message)


def _part_label(addon_id: str, labels: Dict[str, str]) -> str:
    """An addon a setup installs, as the checklist names it: a skin as S.SKIN_ROW, a language resource as
    S.LANGUAGE_ROW, any other addon by the preset's name for it (labels: SetupResult.labels)."""
    if addon_id.startswith(_SKIN_PREFIX):
        return text(S.SKIN_ROW, name=skin_name(addon_id))
    if addon_id.startswith(_LANGUAGE_PREFIX):
        return text(S.LANGUAGE_ROW, name=language_name(addon_id))
    return labels.get(addon_id, addon_id)


def _failed_items(result: SetupResult) -> List[str]:
    """What did not work, as short items, each once, in the order it happened: an addon that did not install
    (_part_label), S.SKIN_ROW for a skin not switched to, S.LAYOUT_ROW for an addon's settings skipped, one
    S.KODI_SETTINGS_ROW counting the Kodi settings Kodi refused (their ids are in the log), S.OLD_ADDON for an old addon
    a replace left. "repository" and "gave_up" have no item: the log and the heading tell them."""
    refused = sum(1 for failure in result.failures if failure.startswith("setting:"))
    items = []  # type: List[str]
    for failure in result.failures:
        kind, _, subject = failure.partition(":")
        if kind == "install":
            items.append(_part_label(subject, result.labels))
        elif kind == "skin":
            items.append(text(S.SKIN_ROW, name=skin_name(subject)))
        elif kind == "layout-missing":
            items.append(text(S.LAYOUT_ROW, name=result.labels.get(subject, subject)))
        elif kind == "setting":
            items.append(text(S.KODI_SETTINGS_ROW, count=refused))
        elif kind == "replace":
            items.append(text(S.OLD_ADDON, name=subject))
    return list(dict.fromkeys(items))


def show_setup_result(result: SetupResult) -> bool:
    """Tell the user how a preset's setup ended, in the information dialog (show_info); True when they want the parts
    that failed retried now.

    The heading is S.READY or S.PARTIAL (a given-up setup: S.TITLE, with S.SETUP_GAVE_UP in the summary). The summary
    tells how to sign in (S.SIGN_IN and a S.HINT_ROW per addon), the left column what installed (S.COL_INSTALLED), the
    right one what did not (S.COL_FAILED, _failed_items; hidden when nothing did). With parts to retry (result.retry)
    the buttons are S.RETRY_FAILED_BUTTON and S.CLOSE, else only S.CLOSE. An aborted setup (Kodi is shutting down)
    shows nothing. The failures and notes go to the Kodi log.
    """
    what = text(S.NAME_VERSION, name=result.name, version=result.version)
    for failure in result.failures:
        log("preset %s failed: %s" % (what, failure), xbmc.LOGWARNING)
    for note in result.notes:
        log("preset %s: %s" % (what, note))
    if result.status == "aborted":
        return False
    if result.status == GAVE_UP:
        heading, summary = text(S.TITLE), [text(S.SETUP_GAVE_UP, n=MAX_ATTEMPTS)]
    else:
        heading = text(S.PARTIAL if result.status == "partial" else S.READY, name=result.name, version=result.version)
        summary = []
    if result.login_hints:
        summary.append(text(S.SIGN_IN))
        summary.extend(text(S.HINT_ROW, name=name, hint=hint) for name, hint in result.login_hints)
    installed = [_part_label(addon_id, result.labels) for addon_id in result.installed]
    failed = _failed_items(result)
    retry = bool(result.retry)
    answer = show_info(
        heading, CR.join(summary), text(S.COL_INSTALLED, count=len(installed)), installed,
        text(S.COL_FAILED, count=len(failed)) if failed else "", failed,
        text(S.RETRY_FAILED_BUTTON if retry else S.CLOSE), text(S.CLOSE) if retry else None,
    )  # fmt: skip
    return retry and answer is True


# ---- telling an install or restore outcome ---------------------------------------------------------

_SENTENCES = {
    "unfinished_install": S.UNFINISHED_INSTALL,
    "kodi_version": S.WRONG_KODI,
    "no_space": S.NO_SPACE,
    "cancelled": S.CANCELLED,
    "backup_failed": S.BACKUP_FAILED,
    "save_failed": S.SAVE_FAILED,
    "invalid_backup": S.INVALID_BACKUP,
    "apply_failed_restored": S.APPLY_FAILED_RESTORED,
}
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
