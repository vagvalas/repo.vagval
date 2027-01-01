"""Remembers a view (list, posters, ...) for each kind of screen, as Val TV does.

Kodi cannot tell an add-on which view is on screen. But when the first item of a
listing is pressed, the listing itself has the focus, and its control number is
the number of the view. So the user sets up a sample screen and presses its first
item. Views are kept per skin, because every skin has its own numbers.
"""
import json
import os

import xbmc
import xbmcgui
import xbmcvfs

KINDS = ("lists", "movies", "tvshows", "menu")
CONTENT = {"movies": "movies", "tvshows": "tvshows"}
MEDIA_WINDOWS = (10025, 10502, 10001, 10002)


class Views:
    def __init__(self, addon):
        self.id = addon.getAddonInfo("id")
        self.path = os.path.join(xbmcvfs.translatePath(addon.getAddonInfo("profile")), "views.json")

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def kept(self, kind):
        entry = self._load().get(xbmc.getSkinDir(), {}).get(kind, {})
        return entry if isinstance(entry.get("id"), int) else {}

    def keep_shown(self, kind):
        """Called when the first item of a sample is pressed. Returns the view's name, or None."""
        shown = xbmc.getInfoLabel("Container.FolderPath")
        try:
            number = xbmcgui.Window(xbmcgui.getCurrentWindowId()).getFocusId()
        except RuntimeError:  # nothing has the focus
            number = -1
        if kind not in KINDS or not shown.startswith(f"plugin://{self.id}/") or not 50 <= number < 10000:
            return None
        data = self._load()
        name = xbmc.getInfoLabel("Container.Viewmode") or str(number)
        data.setdefault(xbmc.getSkinDir(), {})[kind] = {"id": number, "name": name}
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path + ".tmp", "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
        os.replace(self.path + ".tmp", self.path)
        return name

    def forget(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def apply(self, kind, address):
        """Switch to the kept view once Kodi shows this very listing. Kodi stores a view per folder,
        so switching too early would change the folder the user came from; widgets are left alone."""
        number = self.kept(kind).get("id")
        if not number or not (xbmc.getCondVisibility("Window.IsMedia") or xbmcgui.getCurrentWindowId() in MEDIA_WINDOWS):
            return
        monitor = xbmc.Monitor()
        for _ in range(100):  # up to 5 seconds: long lists take a moment to show
            if xbmc.getInfoLabel("Container.FolderPath") == address:
                xbmc.executebuiltin(f"Container.SetViewMode({number})")
                return
            if monitor.waitForAbort(0.05):
                return
