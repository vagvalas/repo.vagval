"""Fake xbmcaddon: addon info and settings come from the shared state."""

from fakestate import STATE


class Addon:
    def __init__(self, id="plugin.program.vagval"):
        self._id = id

    def getAddonInfo(self, id):
        return STATE.addon_info.get(self._id, {}).get(id, "")

    def getSetting(self, id):
        return STATE.settings.get(id, "")

    def setSetting(self, id, value):
        STATE.settings[id] = str(value)
        return True

    def getLocalizedString(self, id):
        return ""
