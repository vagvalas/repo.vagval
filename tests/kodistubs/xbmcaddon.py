from kodistate import STRINGS, state


class Addon(object):
    def __init__(self, id=None):
        self.id = id or "plugin.video.valtream"

    def getSetting(self, key):
        return state.settings.get(key, "")

    def setSetting(self, key, value):
        state.settings[key] = value

    def getLocalizedString(self, sid):
        if sid not in STRINGS:
            state.missing_strings.append(sid)
            return ""
        return STRINGS[sid]

    def getAddonInfo(self, key):
        if key == "profile":
            return "special://profile/addon_data/%s/" % self.id
        if key == "id":
            return self.id
        if key == "path":
            return state.addon_root
        return ""

    def openSettings(self):
        state.opened_settings += 1
