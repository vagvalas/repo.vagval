"""Fake xbmcgui: dialogs are recorded in STATE.dialogs (and STATE.progress for DialogProgress, STATE.progress_bg for
DialogProgressBG), questions are answered from the shared state, window properties live in STATE.window_props."""

from fakestate import STATE

NOTIFICATION_INFO, NOTIFICATION_WARNING, NOTIFICATION_ERROR = "info", "warning", "error"


class InfoTagVideo:
    def __init__(self, item):
        self._item = item

    def setPlot(self, plot):
        self._item.plot = plot


class ListItem:
    def __init__(self, label="", label2="", path="", offscreen=False):
        self._label = label
        self._label2 = label2
        self.path = path
        self.art = {}
        self.plot = ""
        self.properties = {}
        self.context_menu = []  # (label, builtin) of each addContextMenuItems entry

    def addContextMenuItems(self, items, replaceItems=False):
        self.context_menu.extend(items)

    def getLabel(self):
        return self._label

    def setLabel(self, label):
        self._label = label

    def getLabel2(self):
        return self._label2

    def setLabel2(self, label):
        self._label2 = label

    def setArt(self, dictionary):
        self.art.update(dictionary)

    def getArt(self, key):
        return self.art.get(key, "")

    def setProperty(self, key, value):
        self.properties[key.lower()] = value

    def getProperty(self, key):
        return self.properties.get(key.lower(), "")

    def getVideoInfoTag(self):
        return InfoTagVideo(self)


class Dialog:
    def yesno(self, heading, message, nolabel="", yeslabel="", autoclose=0, defaultbutton=0):
        STATE.dialogs.append(
            {"kind": "yesno", "heading": heading, "message": message, "nolabel": nolabel, "yeslabel": yeslabel}
        )
        return STATE.next_yesno()

    def ok(self, heading, message):
        STATE.dialogs.append({"kind": "ok", "heading": heading, "message": message})
        return True

    def notification(self, heading, message, icon="", time=5000, sound=True):
        STATE.dialogs.append({"kind": "notification", "heading": heading, "message": message})
        return True

    def textviewer(self, heading, text, usemono=False):
        STATE.dialogs.append({"kind": "textviewer", "heading": heading, "message": text})

    def browse(self, type, heading, shares, mask="", useThumbs=False, treatAsFolder=False, defaultt="",
               enableMultiple=False):  # fmt: skip
        STATE.dialogs.append({"kind": "browse", "heading": heading, "message": "", "type": type, "shares": shares})
        return STATE.browse_answer

    def multiselect(self, heading, options, autoclose=0, preselect=None, useDetails=False):
        STATE.dialogs.append({"kind": "multiselect", "heading": heading, "message": "", "options": list(options),
                              "preselect": preselect})  # fmt: skip
        if STATE.multiselect_answer == "preselect":
            return list(preselect or [])
        return STATE.multiselect_answer

    def select(self, heading, list, autoclose=0, preselect=-1, useDetails=False):
        STATE.dialogs.append({"kind": "select", "heading": heading, "message": "", "options": [str(x) for x in list]})
        return STATE.select_answers.pop(0) if STATE.select_answers else -1


class DialogProgress:
    def create(self, heading, message=""):
        STATE.progress.append(("create", (heading, message)))

    def update(self, percent, message=""):
        STATE.progress.append(("update", (percent, message)))

    def iscanceled(self):
        return STATE.progress_cancelled

    def close(self):
        STATE.progress.append(("close", ()))


class DialogProgressBG:
    def __init__(self):
        self._finished = False

    def create(self, heading, message=""):
        STATE.progress_bg.append(("create", (heading, message)))

    def update(self, percent=0, heading="", message=""):
        STATE.progress_bg.append(("update", (percent, heading, message)))

    def isFinished(self):
        return self._finished

    def close(self):
        self._finished = True
        STATE.progress_bg.append(("close", ()))


class Window:
    def __init__(self, existingWindowId=-1):
        self._id = existingWindowId

    def getProperty(self, key):
        return STATE.window_props.get((self._id, key.lower()), "")

    def setProperty(self, key, value):
        STATE.window_props[(self._id, key.lower())] = value

    def clearProperty(self, key):
        STATE.window_props.pop((self._id, key.lower()), None)
