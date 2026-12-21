from kodistate import state

NOTIFICATION_INFO, NOTIFICATION_WARNING, NOTIFICATION_ERROR = "info", "warning", "error"


class InfoTagVideo(object):
    def __init__(self):
        self.values = {}

    def __getattr__(self, name):
        if name.startswith("set"):
            def setter(value, *args, **kwargs):
                self.values[name[3:].lower()] = value
            return setter
        raise AttributeError(name)


class ListItem(object):
    def __init__(self, label="", label2="", path="", offscreen=False):
        self.label, self.path = label, path
        self.art, self.props, self.context = {}, {}, []
        self.tag = InfoTagVideo()
        self.mime = None
        self.content_lookup = True

    def setArt(self, art):
        self.art.update(art)

    def setProperty(self, k, v):
        self.props[k] = v

    def addContextMenuItems(self, items):
        self.context.extend(items)

    def getVideoInfoTag(self):
        return self.tag

    def setMimeType(self, mime):
        self.mime = mime

    def setContentLookup(self, flag):
        self.content_lookup = flag

    def getPath(self):
        return self.path


class Dialog(object):
    def notification(self, heading, message, icon=NOTIFICATION_INFO, time=5000, sound=True):
        state.dialogs.append(("notification", message))

    def ok(self, heading, message):
        state.dialogs.append(("ok", message))
        return True

    def yesno(self, heading, message, *args, **kwargs):
        state.dialogs.append(("yesno", message))
        return state.yesno_answer

    def textviewer(self, heading, text, usemono=False):
        state.dialogs.append(("textviewer", heading + "\n" + text))


class DialogProgressBG(object):
    def create(self, heading, message=""):
        state.dialogs.append(("progress", message))

    def update(self, percent=0, heading="", message=""):
        pass

    def close(self):
        pass
