"""State shared by the fake Kodi modules (xbmc, xbmcgui, xbmcplugin, xbmcaddon, xbmcvfs).

The fakes are for the tests of vagval/kodi/ only: tests/kodi/conftest.py puts this folder first on sys.path and
calls STATE.reset(root) before every test, so nothing carries over. Nothing under vagval/core imports them.

Time is virtual: xbmc.Monitor().waitForAbort(n) and xbmc.sleep(ms) never block, they move STATE.now forward and
run what was scheduled for then. STATE.waits lists every wait, so a test can see how long the code "waited".
"""

import json
import os
from typing import Any, Callable, Dict, List, Optional, Set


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
        self.skin = "skin.estuary"
        self.skin_confirm = True  # changing the skin asks "keep this skin?" in yesnodialog
        self.skin_keeps = True  # ...and a click on it keeps the new skin
        self.skin_applies = True  # False: the setting is accepted but the skin does not change
        self.jsonrpc_replies = {}  # type: Dict[str, Any]  # method -> reply dict, callable(params) or raw string
        self.logs = []  # type: List[str]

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
        self.settings = {}  # type: Dict[str, str]

        # xbmcgui
        self.dialogs = []  # type: List[Dict[str, Any]]
        self.yesno_answer = True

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
        if text.startswith("system.hasaddon(") and text.endswith(")"):
            return text[len("system.hasaddon("):-1] in self.installed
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
        if method == "Settings.SetSettingValue" and params.get("setting") == "lookandfeel.skin":
            return self._set_skin(str(params.get("value")))
        return {"error": {"code": -32601, "message": "Method not found."}}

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


STATE = FakeKodi()
