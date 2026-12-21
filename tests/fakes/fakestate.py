"""State shared by the fake Kodi modules (xbmc, xbmcgui, xbmcplugin, xbmcaddon, xbmcvfs).

The fakes are for the tests of vagval/kodi/ only: tests/kodi/conftest.py puts this folder first on sys.path and
calls STATE.reset(root) before every test, so nothing carries over. Nothing under vagval/core imports them.

Time is virtual: xbmc.Monitor().waitForAbort(n) and xbmc.sleep(ms) never block, they move STATE.now forward and
run what was scheduled for then. STATE.waits lists every wait, so a test can see how long the code "waited".

For the wizard's screens: STATE.items / STATE.listing are what xbmcplugin listed, STATE.dialogs what xbmcgui showed,
the fake xbmcaddon reads the addon's own strings.po and settings.xml defaults, and STATE.opener is a FakeOpener the
router tests hand to the wizard in place of the network.
"""

import json
import os
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

# The wizard addon whose resources/settings.xml and strings.po the fake xbmcaddon reads.
ADDON_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "matrix", "plugin.program.vagval"
)
STRINGS_PO = os.path.join(ADDON_DIR, "resources", "language", "resource.language.en_gb", "strings.po")
SETTINGS_XML = os.path.join(ADDON_DIR, "resources", "settings.xml")


def _arguments(function: str) -> List[str]:
    """The comma-separated arguments of a builtin: "SendClick(a,11)" -> ["a", "11"]."""
    _, _, rest = function.partition("(")
    rest = rest[:-1] if rest.endswith(")") else rest
    return [part.strip() for part in rest.split(",")] if rest else []


class FakeKodi:
    def __init__(self) -> None:
        self.reset(None)

    def reset(self, root: Optional[str] = None) -> None:
        self.root = root
        self.home = self.temp = self.logpath = ""
        if root is not None:
            self.home = os.path.join(root, "home")
            self.temp = os.path.join(root, "temp")
            self.logpath = os.path.join(root, "logpath")
            for folder in (self.home, self.temp, self.logpath):
                os.makedirs(folder, exist_ok=True)

        # xbmc: what the code under test asked for
        self.builtins = []  # type: List[str]
        self.jsonrpc = []  # type: List[Dict[str, Any]]
        self.cond_log = []  # type: List[str]
        # xbmc: what Kodi answers
        self.conditions = set()  # type: Set[str]  # lower-case conditions that are true
        self.windows = set()  # type: Set[str]  # lower-case names of the dialogs that are on screen
        self.installed = {}  # type: Dict[str, bool]  # lower-case addon id -> enabled
        # Addons.GetAddons: the ids Kodi's repositories offer besides what is installed; None: it answers an error
        self.repo_addons = None  # type: Optional[Set[str]]
        self.getaddons_all = True  # False: an older Kodi that refuses {"installed": "all"} (Invalid params)
        self.skin = "skin.estuary"
        self.skin_confirm = True  # changing the skin asks "keep this skin?" in yesnodialog
        self.skin_keeps = True  # ...and a click on it keeps the new skin
        self.skin_applies = True  # False: the setting is accepted but the skin does not change
        self.jsonrpc_replies = {}  # type: Dict[str, Any]  # method -> reply dict, callable(params) or raw string
        self.kodi_settings = {}  # type: Dict[str, Any]  # guisettings id -> value (a bool, int, float, str or list)
        self.kodi_setting_refused = set()  # type: Set[str]  # SetSettingValue answers false for these
        self.kodi_setting_defs = {  # list settings Settings.GetSettings reports: id -> (delimiter, element type)
            "locale.keyboardlayouts": ("|", "string"),
            "videoplayer.autoplaynextitem": (",", "integer"),
            "videolibrary.moviesetartwhitelist": (", ", "string"),
        }  # type: Dict[str, Any]
        self.language = "en"  # xbmc.getLanguage(ISO_639_1)
        self.logs = []  # type: List[str]
        self.log_records = []  # type: List[Any]  # (level, message) of every xbmc.log

        # time
        self.now = 0.0
        self.waits = []  # type: List[float]
        self.abort_requested = False
        self.abort_after_waits = None  # type: Optional[int]
        self._timed = []  # type: List[Any]
        self._seq = 0
        self._rules = []  # type: List[Dict[str, Any]]
        self._dialogs = {}  # type: Dict[str, Dict[str, Optional[Callable[[], None]]]]

        # xbmcaddon
        self.addon_info = {
            "xbmc.addon": {"version": "21.0.0"},
            "plugin.program.vagval": {"id": "plugin.program.vagval", "version": "2.0.0"},
        }  # type: Dict[str, Dict[str, str]]
        self.settings = {}  # type: Dict[str, str]  # what was set; getSetting falls back to settings.xml's defaults
        self.settings_opened = 0
        self.addon_settings = {}  # type: Dict[Tuple[str, str], str]  # (addon id, setting id) -> value of other addons
        self.addon_setting_rejects = set()  # type: Set[Tuple[str, str]]  # setSetting stores nothing for these

        # xbmcgui
        self.dialogs = []  # type: List[Dict[str, Any]]
        self.yesno_answer = True  # the answer to every yes/no question once the queued answers are used up
        self._yesno_queue = []  # type: List[bool]
        self.browse_answer = ""  # what Dialog().browse returns ("" is what Kodi returns when it is cancelled)
        self.progress = []  # type: List[Any]  # ("create" | "update" | "close", args) of every DialogProgress call
        self.progress_cancelled = False  # what DialogProgress.iscanceled() answers
        self.progress_bg = []  # type: List[Any]  # ("create" | "update" | "close", args) of each DialogProgressBG call
        self.multiselect_answer = "preselect"  # type: Any  # what Dialog().multiselect returns ("preselect": that)
        # what the user does in the next WindowXMLDialog: ("click", control id, list position or None) and
        # ("action", action id) steps, each used once; none: it answers by multiselect_answer (fake xbmcgui)
        self.window_clicks = []  # type: List[Tuple[Any, ...]]
        self.select_answers = []  # type: List[int]  # the next Dialog().select answers (then -1: cancelled)
        self.window_props = {}  # type: Dict[Any, str]  # (window id, key) -> value

        # the wizard's own seams (patched in by the router tests)
        self.force_closed = False
        self.opener = FakeOpener()
        self.opener_timeouts = []  # type: List[Any]  # the timeout of each make_kodi_opener call (None: the default)

        # xbmcvfs
        self.vfs_writes = []  # type: List[str]  # the path of every File(...).write(...)
        self.rmdirs = []  # type: List[Any]  # (path, force) of every rmdir
        self.write_ok = True  # False: File.write returns False and writes nothing
        self.short_write = False  # True: File.write reports success but stores only half
        self.short_read = False  # True: File.readBytes returns only half
        self.mkdirs_ok = True  # False: mkdirs does nothing and returns False
        self.rmdir_ok = True  # False: rmdir does nothing and returns False
        self.undeletable = set()  # type: Set[str]  # paths delete() cannot remove

        # xbmcplugin
        self.plugin_calls = []  # type: List[Any]

    # ---- helpers for the wizard tests ------------------------------------------------------------

    def kodi_version(self, version: str) -> None:
        """The internal xbmc.addon version Kodi reports, e.g. "21.3.0"."""
        self.addon_info["xbmc.addon"]["version"] = version

    def yesno_answers(self, answers: List[bool]) -> None:
        """The answers to the next yes/no questions, in order (then yesno_answer)."""
        self._yesno_queue = list(answers)

    def next_yesno(self) -> bool:
        return self._yesno_queue.pop(0) if self._yesno_queue else self.yesno_answer

    @property
    def listing(self) -> List[Dict[str, Any]]:
        """Every xbmcplugin.addDirectoryItem as {"label", "url", "folder", "art", "plot", "context"}."""
        out = []
        for name, args, kwargs in self.plugin_calls:
            if name != "addDirectoryItem":
                continue
            named = dict(zip(("handle", "url", "listitem", "isFolder"), args))
            named.update(kwargs)
            item = named["listitem"]
            out.append({
                "label": item.getLabel(), "url": named["url"], "folder": bool(named.get("isFolder", False)),
                "art": dict(item.art), "plot": item.plot, "context": list(item.context_menu),
            })  # fmt: skip
        return out

    @property
    def items(self) -> List[str]:
        """The labels of the listed items, in order."""
        return [entry["label"] for entry in self.listing]

    @property
    def downloads(self) -> List[str]:
        """The build zips the opener was asked for."""
        return [url for url in self.opener.requests if url.endswith(".zip")]

    def localized(self, string_id: int) -> str:
        return _strings().get(int(string_id), "")

    def setting(self, setting_id: str) -> str:
        if setting_id in self.settings:
            return self.settings[setting_id]
        return _setting_defaults().get(setting_id, "")

    # ---- time ------------------------------------------------------------------------------------

    def at(self, delay: float, action: Callable[[], None]) -> None:
        """Run action `delay` virtual seconds from now (at once for 0)."""
        if delay <= 0:
            action()
            return
        self._seq += 1
        self._timed.append((self.now + delay, self._seq, action))

    def advance(self, seconds: float) -> None:
        self.now += seconds
        while True:
            due = sorted(item for item in self._timed if item[0] <= self.now + 1e-9)
            if not due:
                return
            self._timed.remove(due[0])
            due[0][2]()

    def wait(self, seconds: float) -> bool:
        """xbmc.Monitor().waitForAbort: True when Kodi is shutting down."""
        self.waits.append(seconds)
        self.advance(seconds)
        if self.abort_after_waits is not None and len(self.waits) >= self.abort_after_waits:
            self.abort_requested = True
        return self.abort_requested

    # ---- builtins and dialogs --------------------------------------------------------------------

    def after_builtin(
        self,
        builtin: str,
        show: Optional[str] = None,
        show_after: float = 0.0,
        then_has_addon: Any = None,
        after: float = 0.0,
    ) -> None:
        """When `builtin` runs: the dialog `show` comes up (after show_after seconds) and the addon named by the
        builtin (then_has_addon=True) or by then_has_addon becomes installed once the dialog is confirmed with
        SendClick(show,11); without `show` it becomes installed `after` seconds later."""
        self._rules.append({"builtin": builtin, "show": show, "show_after": show_after, "addon": then_has_addon, "after": after})

    def show_dialog(
        self, window: str, on_click: Optional[Callable[[], None]] = None,
        on_expire: Optional[Callable[[], None]] = None, expires_in: float = 0.0,
    ) -> None:
        name = window.lower()
        self.windows.add(name)
        self._dialogs[name] = {"click": on_click, "expire": on_expire}
        if on_expire is not None and expires_in > 0:
            token = self._dialogs[name]
            self.at(expires_in, lambda: self._expire(name, token))

    def _expire(self, name: str, token: Any) -> None:
        if self._dialogs.get(name) is token and name in self.windows:  # still the same dialog, still unanswered
            self.windows.discard(name)
            del self._dialogs[name]
            expire = token["expire"]
            if expire:
                expire()

    def _click(self, window: str) -> None:
        name = window.lower()
        if name not in self.windows:
            return
        self.windows.discard(name)
        click = self._dialogs.pop(name, {}).get("click")
        if click:
            click()

    def run_builtin(self, function: str) -> None:
        self.builtins.append(function)
        name = function.partition("(")[0].lower()
        args = _arguments(function)
        if name == "sendclick" and len(args) >= 2 and args[1] == "11":
            self._click(args[0])
        for rule in self._rules:
            if rule["builtin"] != function:
                continue
            addon = args[0] if rule["addon"] is True else rule["addon"]
            effect = (lambda a=addon: self.installed.__setitem__(str(a).lower(), True)) if addon else None
            if rule["show"]:
                self.at(rule["show_after"], lambda w=rule["show"], e=effect: self.show_dialog(w, on_click=e))
            elif effect:
                self.at(rule["after"], effect)

    # ---- conditions ------------------------------------------------------------------------------

    def condition(self, expression: str) -> bool:
        self.cond_log.append(expression)
        text = expression.strip().lower()
        if text.startswith("window.isactive(") and text.endswith(")"):
            return text[len("window.isactive("):-1] in self.windows
        return text in self.conditions

    # ---- json-rpc --------------------------------------------------------------------------------

    def rpc(self, request_text: str) -> str:
        request = json.loads(request_text)
        self.jsonrpc.append(request)
        method, params = request.get("method"), request.get("params") or {}
        reply = self.jsonrpc_replies.get(method)
        if reply is None:
            reply = self._default_reply(method, params)
        elif callable(reply):
            reply = reply(params)
        if isinstance(reply, str):
            return reply
        answer = {"id": request.get("id"), "jsonrpc": "2.0"}
        answer.update(reply)
        return json.dumps(answer)

    def _default_reply(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        addon = str(params.get("addonid", "")).lower()
        invalid = {"error": {"code": -32602, "message": "Invalid params."}}
        if method == "Addons.SetAddonEnabled":
            if addon not in self.installed:
                return invalid
            self.installed[addon] = bool(params["enabled"])
            return {"result": "OK"}
        if method == "Addons.GetAddonDetails":
            if addon not in self.installed:
                return invalid
            details = {"addonid": addon, "type": "xbmc.python.script"}  # type: Dict[str, Any]
            if "enabled" in params.get("properties", []):
                details["enabled"] = self.installed[addon]
            return {"result": {"addon": details}}
        if method == "Addons.GetAddons":
            return self._get_addons(params)
        if method == "Settings.SetSettingValue" and params.get("setting") == "lookandfeel.skin":
            return self._set_skin(str(params.get("value")))
        if method == "Settings.GetSettingValue":
            if params.get("setting") not in self.kodi_settings:
                return invalid
            return {"result": {"value": self.kodi_settings[params["setting"]]}}
        if method == "Settings.GetSettings":
            rows = [{"id": k, "type": "list", "delimiter": d, "definition": {"type": t}}
                    for k, (d, t) in self.kodi_setting_defs.items()]
            return {"result": {"settings": rows}}
        if method == "Settings.SetSettingValue":
            return self._set_kodi_setting(str(params.get("setting")), params.get("value"))
        return {"error": {"code": -32601, "message": "Method not found."}}

    def _get_addons(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Addons.GetAddons over STATE.installed and STATE.repo_addons. As Kodi does, an answer with no addons has no
        "addons" key."""
        if self.repo_addons is None:
            return {"error": {"code": -32601, "message": "Method not found."}}
        installed = params.get("installed", True)
        if installed == "all" and not self.getaddons_all:
            return {"error": {"code": -32602, "message": "Invalid params."}}
        offered = {addon.lower() for addon in self.repo_addons} - set(self.installed)
        if installed == "all":
            ids = set(self.installed) | offered
        elif installed is False:
            ids = offered
        else:
            ids = set(self.installed)
        rows = [{"addonid": addon, "type": "xbmc.python.pluginsource", "installed": addon in self.installed}
                for addon in sorted(ids)]  # fmt: skip
        result = {"limits": {"start": 0, "end": len(rows), "total": len(rows)}}  # type: Dict[str, Any]
        if rows:
            result["addons"] = rows
        return {"result": result}

    def _set_kodi_setting(self, setting: str, value: Any) -> Dict[str, Any]:
        """Kodi stores a value of the kind the setting has and refuses any other (a bool is not a number)."""
        invalid = {"error": {"code": -32602, "message": "Invalid params."}}
        if setting not in self.kodi_settings:
            return invalid
        old = self.kodi_settings[setting]
        refused = {"result": False}
        if setting in self.kodi_setting_refused:
            return refused
        if isinstance(old, list):  # a list takes a list whose items are of one kind
            if not isinstance(value, list) or len({type(i) for i in value}) > 1:
                return refused
            kind = self.kodi_setting_defs.get(setting, (",", None))[1]
            wanted = {"integer": int, "number": float, "boolean": bool, "string": str}.get(kind or "")
            if wanted and any(type(i) is not wanted for i in value):
                return refused
        elif type(old) is not type(value):  # Integer needs a JSON int, Number a float, Boolean a bool, ...
            return refused
        self.kodi_settings[setting] = value
        return {"result": True}

    def _set_skin(self, skin: str) -> Dict[str, Any]:
        if self.skin_applies and skin != self.skin:
            old = self.skin
            self.skin = skin

            def revert() -> None:
                self.skin = old

            if self.skin_confirm:  # Kodi reverts when the question is answered "no" or left alone for 10 s
                self.show_dialog(
                    "yesnodialog", on_click=None if self.skin_keeps else revert, on_expire=revert, expires_in=10.0
                )
        return {"result": True}



# ---- the addon's own files -----------------------------------------------------------------------


def _unquote(text: str) -> str:
    """The content of one "..." line of a .po file."""
    body = text.strip()[1:-1]
    return body.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")


def _strings() -> Dict[int, str]:
    """id -> msgid of the addon's strings.po ({} when it is not there)."""
    if not os.path.isfile(STRINGS_PO):
        return {}
    found = {}  # type: Dict[int, str]
    context = None  # type: Optional[int]
    collecting = None  # type: Optional[List[str]]
    with open(STRINGS_PO, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    for line in lines + [""]:
        stripped = line.strip()
        if collecting is not None and stripped.startswith('"'):
            collecting.append(_unquote(stripped))
            continue
        if collecting is not None and context is not None:
            found[context] = "".join(collecting)
            context = None
        collecting = None
        if stripped.startswith("msgctxt "):
            value = _unquote(stripped[len("msgctxt "):])
            context = int(value[1:]) if value.startswith("#") and value[1:].isdigit() else None
        elif stripped.startswith("msgid ") and context is not None:
            collecting = [_unquote(stripped[len("msgid "):])]
    return found


def _setting_defaults() -> Dict[str, str]:
    """setting id -> default of the addon's resources/settings.xml ({} when it is not there)."""
    if not os.path.isfile(SETTINGS_XML):
        return {}
    defaults = {}  # type: Dict[str, str]
    for setting in ET.parse(SETTINGS_XML).getroot().iter("setting"):
        default = setting.find("default")
        defaults[setting.get("id", "")] = (default.text or "") if default is not None else ""
    return defaults


# ---- the network ---------------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self.headers = {"Content-Length": str(len(body))}
        self._body = body
        self._pos = 0

    def read(self, n: int = -1) -> bytes:
        end = len(self._body) if n is None or n < 0 else self._pos + n
        data = self._body[self._pos:end]
        self._pos += len(data)
        return data

    def close(self) -> None:
        pass


class FakeOpener:
    """The opener the wizard gets from make_kodi_opener in the router tests: serves what serve() was given, raises
    a network error (an OSError, like urllib's URLError) for everything else or what fail() names."""

    def __init__(self) -> None:
        self.routes = {}  # type: Dict[str, Any]  # url -> (status, body) or an exception to raise
        self.requests = []  # type: List[str]

    def serve(self, url: str, body: bytes, status: int = 200) -> None:
        self.routes[url] = (status, body)

    def fail(self, url: str, error: Optional[BaseException] = None) -> None:
        self.routes[url] = error or ConnectionRefusedError(61, "Connection refused")

    def __call__(self, url: str, headers: Dict[str, str]) -> FakeResponse:
        self.requests.append(url)
        route = self.routes.get(url)
        if route is None:
            raise OSError("<urlopen error [Errno 8] nodename nor servname provided, or not known>")
        if isinstance(route, BaseException):
            raise route
        status, body = route
        return FakeResponse(status, body)


STATE = FakeKodi()
