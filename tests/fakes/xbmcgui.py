"""Fake xbmcgui: dialogs are recorded in STATE.dialogs (and STATE.progress for DialogProgress, STATE.progress_bg for
DialogProgressBG), questions are answered from the shared state, window properties live in STATE.window_props. A
WindowXMLDialog loads its controls from the addon's real skin XML and plays STATE.window_clicks; the wizard's
information dialog (INFO_XML) is recorded as {"kind": "info", ...} and answered like a yes/no question."""

import os
import traceback
import xml.etree.ElementTree as ET

import xbmc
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


# ---- windows from an addon's skin XML (WindowXMLDialog) -------------------------------------------------

ACTION_PREVIOUS_MENU, ACTION_NAV_BACK = 10, 92


class Action:
    def __init__(self, action_id):
        self._id = action_id

    def getId(self):
        return self._id


class Control:
    def __init__(self, control_id):
        self._id = control_id
        self._visible = True

    def getId(self):
        return self._id

    def setVisible(self, visible):
        self._visible = bool(visible)

    def isVisible(self):
        return self._visible


class ControlLabel(Control):
    def __init__(self, control_id):
        super().__init__(control_id)
        self._label = ""

    def setLabel(self, label="", *args, **kwargs):
        self._label = label

    def getLabel(self):
        return self._label


class ControlButton(ControlLabel):
    pass


class ControlTextBox(Control):
    def __init__(self, control_id):
        super().__init__(control_id)
        self._text = ""

    def setText(self, text):
        self._text = text

    def getText(self):
        return self._text

    def reset(self):
        self._text = ""


class ControlList(Control):
    """A list control: its items are the ListItem objects added (so a property set on one shows in the list), and
    calls records ("reset",), ("addItems", n) and ("addItem",) in order, so a test can tell the list was rebuilt."""

    def __init__(self, control_id):
        super().__init__(control_id)
        self._items = []
        self._selected = -1
        self.calls = []

    def reset(self):
        self.calls.append(("reset",))
        self._items, self._selected = [], -1

    def addItem(self, item):
        self.calls.append(("addItem",))
        self._add(item)

    def addItems(self, items):
        items = list(items)
        self.calls.append(("addItems", len(items)))
        for item in items:
            self._add(item)

    def _add(self, item):
        self._items.append(item if isinstance(item, ListItem) else ListItem(str(item)))
        if self._selected < 0:
            self._selected = 0

    def size(self):
        return len(self._items)

    def getListItem(self, index):
        if not 0 <= index < len(self._items):
            raise RuntimeError("Index out of range")
        return self._items[index]

    def getSelectedPosition(self):
        return self._selected

    def selectItem(self, item):
        if 0 <= item < len(self._items):
            self._selected = item


_CONTROL_TYPES = {"label": ControlLabel, "button": ControlButton, "list": ControlList, "textbox": ControlTextBox}
INFO_XML = "vagval-info.xml"  # the wizard's information dialog: recorded and answered as a question (see below)


def _load_controls(xml_path):
    """(id -> fake control of every control with an id in the window XML (another type: a plain Control), the id of
    its <defaultcontrol> or None)."""
    root = ET.parse(xml_path).getroot()
    controls = {}
    for element in root.iter("control"):
        if element.get("id"):
            control_id = int(element.get("id"))
            controls[control_id] = _CONTROL_TYPES.get(element.get("type"), Control)(control_id)
    default = (root.findtext("defaultcontrol") or "").strip()
    return controls, int(default) if default.isdigit() else None


def _can_focus(control):
    """A button can take the focus; a list only once it has items."""
    return isinstance(control, ControlButton) or (isinstance(control, ControlList) and control.size() > 0)


class WindowXMLDialog:
    """A dialog from an addon's skin XML, as Kodi finds it: <scriptPath>/resources/skins/<defaultSkin>/<defaultRes>/
    <xmlFilename> (no skin of ours has it); a missing file raises RuntimeError, as Kodi's constructor does. Its
    controls are those the XML declares with an id; they exist from doModal on (getControl raises before, as in Kodi).

    doModal focuses <defaultcontrol> first, as Kodi does before it queues onInit, but only when that control can take
    the focus then (an empty list cannot: getFocusId then raises, as Kodi's does with nothing focused). Then it runs
    onInit, records the window in STATE.dialogs ({"kind": "window", "xml", "heading": control 1's label,
    "options": the labels of list 100, "preselect": the indices of its items whose "checked" property is "true"}), then
    plays STATE.window_clicks, each step used once: ("click", control id, position or None) selects the position in a
    list, then calls onClick (a click on a hidden control does nothing, as in Kodi); ("action", action id) calls
    onAction. With no steps it answers as the multiselect fake did, by STATE.multiselect_answer: "preselect" clicks OK
    (201) as it is, None clicks Cancel (202), a list sets exactly those rows "checked" and clicks OK. doModal returns
    once the window is closed or the steps are used up. An exception raised in onInit, onClick or onAction never leaves
    doModal: as in Kodi, it is logged at LOGERROR ("EXCEPTION Thrown ...") and the window stays open.

    The information dialog (INFO_XML) is recorded as {"kind": "info", "xml", "heading": control 1's label, "summary":
    textbox 3's text, "left_title" / "left": label 111 and the labels of list 110, "right_title" / "right": label 121
    and list 120 ("" and [] for a hidden one), "buttons": the labels of the visible buttons 201 and 202, "focus": the
    control focused after onInit}. With no steps it is answered as a yes/no question (STATE.next_yesno): True clicks
    201, False 202; with 202 hidden it clicks 201 and takes no answer, as an ok dialog takes none.
    """

    def __init__(self, xmlFilename, scriptPath, defaultSkin="Default", defaultRes="720p", isMedia=False):
        self._xml = xmlFilename
        self._path = os.path.join(scriptPath, "resources", "skins", defaultSkin, defaultRes, xmlFilename)
        if not os.path.isfile(self._path):
            raise RuntimeError("XML File for Window is missing")
        self._controls = None
        self._open = False
        self._focused = None

    def getControl(self, iControlId):
        control = (self._controls or {}).get(iControlId)
        if control is None:
            raise RuntimeError("Non-Existent Control %d" % iControlId)
        return control

    def setFocusId(self, iControlId):
        self._focused = iControlId

    def getFocusId(self):
        if self._focused is None:
            raise RuntimeError("No control in this window has focus")
        return self._focused

    def onInit(self):
        pass

    def onClick(self, controlId):
        pass

    def onAction(self, action):
        if action.getId() in (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK):
            self.close()

    def close(self):
        self._open = False

    def doModal(self):
        self._controls, default = _load_controls(self._path)
        self._open = True
        self._focused = default if default is not None and _can_focus(self._controls.get(default)) else None
        self._callback(self.onInit)
        STATE.dialogs.append(self._info_record() if self._xml == INFO_XML else self._record())
        if self._open and not STATE.window_clicks and self._xml == INFO_XML:
            self._answer_as_yesno()
        elif self._open and not STATE.window_clicks:
            self._answer_as_multiselect()
        while self._open and STATE.window_clicks:
            step = STATE.window_clicks.pop(0)
            if step[0] == "click":
                _, control_id, position = step
                if not self.getControl(control_id).isVisible():
                    continue  # Kodi never clicks a hidden control
                if position is not None:
                    self.getControl(control_id).selectItem(position)
                self._callback(self.onClick, control_id)
            elif step[0] == "action":
                self._callback(self.onAction, Action(step[1]))
            else:
                raise ValueError("unknown window step %r" % (step,))
        self._open = False

    @staticmethod
    def _callback(function, *args):
        try:
            function(*args)
        except Exception:
            xbmc.log("EXCEPTION Thrown (PythonToCppException) : %s" % traceback.format_exc(), xbmc.LOGERROR)

    def _rows(self):
        listing = self._controls.get(100)
        if not isinstance(listing, ControlList):
            return []
        return [listing.getListItem(n) for n in range(listing.size())]

    def _record(self):
        heading = self._controls.get(1)
        rows = self._rows()
        return {
            "kind": "window", "xml": self._xml, "message": "",
            "heading": heading.getLabel() if isinstance(heading, ControlLabel) else "",
            "options": [item.getLabel() for item in rows],
            "preselect": [n for n, item in enumerate(rows) if item.getProperty("checked") == "true"],
        }  # fmt: skip

    def _shown(self, control_id, kind):
        control = self._controls.get(control_id)
        return control if isinstance(control, kind) and control.isVisible() else None

    def _info_record(self):
        def label(control_id):
            control = self._shown(control_id, ControlLabel)
            return control.getLabel() if control is not None else ""

        def items(control_id):
            control = self._shown(control_id, ControlList)
            return [control.getListItem(n).getLabel() for n in range(control.size())] if control is not None else []

        summary = self._shown(3, ControlTextBox)
        return {
            "kind": "info", "xml": self._xml, "heading": label(1), "summary": summary.getText() if summary else "",
            "left_title": label(111), "left": items(110), "right_title": label(121), "right": items(120),
            "buttons": [label(n) for n in (201, 202) if self._shown(n, ControlButton) is not None],
            "focus": self._focused,
        }  # fmt: skip

    def _answer_as_yesno(self):
        if self._shown(202, ControlButton) is None:
            self._callback(self.onClick, 201)
            return
        self._callback(self.onClick, 201 if STATE.next_yesno() else 202)

    def _answer_as_multiselect(self):
        answer = STATE.multiselect_answer
        if answer is None:
            self._callback(self.onClick, 202)
            return
        if answer != "preselect":
            for n, item in enumerate(self._rows()):
                item.setProperty("checked", "true" if n in answer else "false")
        self._callback(self.onClick, 201)
