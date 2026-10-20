"""Fake xbmcaddon: addon info and settings come from the shared state.

getSetting falls back to the defaults in the wizard's resources/settings.xml and getLocalizedString reads its
strings.po, so a test that checks a label also checks that the string and setting ids match those files.
"""

from fakestate import STATE


class Addon:
    def __init__(self, id="plugin.program.vagval"):
        self._id = id

    def getAddonInfo(self, id):
        return STATE.addon_info.get(self._id, {}).get(id, "")

    def getSetting(self, id):
        return STATE.setting(id)

    def setSetting(self, id, value):
        STATE.settings[id] = str(value)
        return True

    def getLocalizedString(self, id):
        return STATE.localized(id) if self._id == "plugin.program.vagval" else ""

    def openSettings(self):
        STATE.settings_opened += 1
