"""Shared state for the Kodi stub modules used by the Val TV tests."""
import json
import os
import re

ADDON_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "matrix", "plugin.video.valtream")


def _load_strings():
    path = os.path.join(ADDON_ROOT, "resources", "language", "resource.language.en_gb",
                        "strings.po")
    out = {}
    with open(path, encoding="utf-8") as f:
        text = f.read()
    for sid, msgid in re.findall(r'msgctxt "#(\d+)"\nmsgid "((?:[^"\\]|\\.)*)"', text):
        out[int(sid)] = msgid.replace('\\"', '"')
    return out


STRINGS = _load_strings()


class State(object):
    def reset(self, root):
        self.root = root
        self.kodi_profile = os.path.join(root, "kodi")
        self.settings = {"server": "", "username": "", "password": "", "stream_format": "0",
                         "category_filter": "", "hide_adult": "true", "now_playing": "true",
                         "user_agent": "", "timeout": "20"}
        self.logs = []
        self.items = []
        self.ended = []
        self.resolved = []
        self.content = None
        self.builtins = []
        self.dialogs = []
        self.missing_strings = []
        self.yesno_answer = True
        self.keyboard_text = None
        self.infolabels = {"System.BuildVersion": "21.1 (21.1.0) Git:20240818-1d7c4e6b8c",
                           "Container.Viewmode": "Poster"}
        self.pvr = None  # None = not installed, else {"enabled": bool, "version": "21.11.0"}
        self.install_works = True
        self.jsonrpc_calls = []
        self.opened_settings = 0
        self.skin = "skin.estuary"
        self.conditions = {}
        self.window_id = 10025
        self.focus_id = 51
        self.select_answer = -1
        self.keyboard_defaults = []
        self.addon_root = ADDON_ROOT
        self.props = {}
        self.numeric_answers = []
        self.select_answers = []
        self.keyboard_queue = []

    # JSON-RPC as Kodi would answer it for pvr.iptvsimple
    def jsonrpc(self, raw):
        req = json.loads(raw)
        self.jsonrpc_calls.append((req["method"], req["params"]))
        if req["method"] == "Addons.GetAddonDetails":
            if self.pvr is None:
                return json.dumps({"error": {"code": -32602, "message": "Invalid params."}})
            addon = dict(self.pvr, addonid=req["params"]["addonid"])
            return json.dumps({"result": {"addon": addon}})
        if req["method"] == "Addons.SetAddonEnabled":
            if self.pvr is not None:
                self.pvr["enabled"] = bool(req["params"]["enabled"])
            return json.dumps({"result": "OK"})
        return json.dumps({"error": {"message": "unknown"}})

    def builtin(self, cmd):
        self.builtins.append(cmd)
        if cmd.startswith("InstallAddon(") and self.install_works:
            self.pvr = {"enabled": True, "version": "21.11.0"}

    def translate(self, path):
        if path.startswith("special://profile/"):
            return os.path.join(self.kodi_profile, path[len("special://profile/"):])
        return path


state = State()
