"""Fake xbmcaddon: addon info and settings come from the shared state.

The wizard's own getSetting falls back to the defaults in its resources/settings.xml and getLocalizedString reads
its strings.po, so a test that checks a label also checks that the string and setting ids match those files.
Any other addon is only there when it is installed: Addon(id) raises RuntimeError for an id Kodi does not know,
and its settings live in STATE.addon_settings.
"""

from fakestate import STATE

_OWN = ("plugin.program.vagval", "xbmc.addon")


class Addon:
    def __init__(self, id="plugin.program.vagval"):
        if id not in _OWN and id.lower() not in STATE.installed:
            raise RuntimeError("Unknown addon id '%s'." % id)
        self._id = id

    def _own(self):
        return self._id in _OWN

    def getAddonInfo(self, id):
        return STATE.addon_info.get(self._id, {}).get(id, "")

    def getSetting(self, id):
        if not self._own():
            return STATE.addon_settings.get((self._id, id), "")
        return STATE.setting(id)

    def setSetting(self, id, value):
        if not self._own():
            if (self._id, id) not in STATE.addon_setting_rejects:
                STATE.addon_settings[(self._id, id)] = str(value)
            return True
        STATE.settings[id] = str(value)
        return True

    def getLocalizedString(self, id):
        return STATE.localized(id) if self._id == "plugin.program.vagval" else ""

    def openSettings(self):
        STATE.settings_opened += 1
