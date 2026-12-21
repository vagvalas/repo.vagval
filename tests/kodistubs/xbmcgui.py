from kodistate import state

NOTIFICATION_INFO, NOTIFICATION_WARNING, NOTIFICATION_ERROR = "info", "warning", "error"


SETTERS = {"setMediaType": str, "setTitle": str, "setPlot": str, "setYear": int,
           "setRating": float, "setDuration": int, "setGenres": list, "setTvShowTitle": str,
           "setSeason": int, "setEpisode": int, "setFirstAired": str, "setDateAdded": str}


class InfoTagVideo(object):
    """Accepts only the InfoTagVideo setters Val TV uses, with Kodi's argument types."""

    def __init__(self):
        self.values = {}

    def __getattr__(self, name):
        if name not in SETTERS:
            raise AttributeError(name)
        kind = SETTERS[name]

        def setter(value, *args, **kwargs):
            assert isinstance(value, kind) and not isinstance(value, bool), (name, value)
            if kind is list:
                assert all(isinstance(v, str) for v in value), (name, value)
            self.values[name[3:].lower()] = value
        return setter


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


def getCurrentWindowId():
    return state.window_id


class Window(object):
    def __init__(self, window_id=-1):
        self.window_id = window_id

    def getFocusId(self):
        if state.focus_id == -1:
            raise RuntimeError("No control in this window has focus")
        return state.focus_id


class Dialog(object):
    def select(self, heading, options, autoclose=0, preselect=-1, useDetails=False):
        state.dialogs.append(("select", list(options)))
        return state.select_answer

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
