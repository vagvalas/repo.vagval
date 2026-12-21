from kodistate import state

LOGDEBUG, LOGINFO, LOGWARNING, LOGERROR, LOGFATAL = 0, 1, 2, 3, 4


def log(msg, level=LOGDEBUG):
    state.logs.append((level, msg))


def getUserAgent():
    return "Kodi/21.1 (Macintosh; Intel Mac OS X 14_6) App_Bitness/64 Version/21.1"


def getInfoLabel(label):
    return state.infolabels.get(label, "")


def getSkinDir():
    return state.skin


KNOWN_CONDITIONS = ("Window.IsMedia", "Window.IsActive(contextmenu)")


def getCondVisibility(condition):
    # Kodi answers False to a condition it does not know, which hides typos: fail instead.
    assert condition in KNOWN_CONDITIONS or condition.startswith("System.HasAddon("), condition
    return bool(state.conditions.get(condition, False))


def executebuiltin(cmd, wait=False):
    state.builtin(cmd)


def executeJSONRPC(raw):
    return state.jsonrpc(raw)


class Monitor(object):
    def waitForAbort(self, timeout=None):
        return False

    def abortRequested(self):
        return False


class Keyboard(object):
    def __init__(self, default="", heading="", hidden=False):
        self.heading = heading
        self.hidden = hidden
        self.text = None
        state.keyboard_defaults.append(default)

    def doModal(self):
        state.dialogs.append(("keyboard", self.heading, self.hidden))
        self.text = state.keyboard_queue.pop(0) if state.keyboard_queue else state.keyboard_text

    def isConfirmed(self):
        return self.text is not None

    def getText(self):
        return self.text or ""
