"""The fake WindowXMLDialog itself (tests/fakes/xbmcgui.py), driven by a small recording dialog over the wizard's real
checklist XML rather than by ui.ChecklistDialog: its multiselect_answer adapter, Kodi's focus of <defaultcontrol>
before onInit, and how it swallows an exception raised in a callback, as Kodi does."""

import pytest

import xbmcgui
from fakestate import ADDON_DIR

ROWS = ["a", "b", "c", "d"]


class Recorder(xbmcgui.WindowXMLDialog):
    """Fills list 100 with ROWS (b and d "checked") in onInit and records each click; OK and Cancel close it."""

    def onInit(self):
        self.clicks = []
        self.getControl(100).addItems([self._row(n, label) for n, label in enumerate(ROWS)])

    @staticmethod
    def _row(n, label):
        item = xbmcgui.ListItem(label)
        item.setProperty("checked", "true" if n % 2 else "false")
        return item

    def onClick(self, controlId):
        self.clicks.append(controlId)
        if controlId in (201, 202):
            self.close()

    def checked(self):
        rows = self.getControl(100)
        return [n for n in range(rows.size()) if rows.getListItem(n).getProperty("checked") == "true"]


def show(dialog_class=Recorder):
    dialog = dialog_class("vagval-checklist.xml", ADDON_DIR, "default", "1080i")
    dialog.doModal()
    return dialog


@pytest.mark.parametrize("answer, clicks, checked", [
    ("preselect", [201], [1, 3]),  # OK, the rows as they are
    (None, [202], [1, 3]),  # Cancel
    ([0, 2], [201], [0, 2]),  # exactly these rows ticked, then OK
])  # fmt: skip
def test_without_a_script_the_window_answers_by_multiselect_answer(fakes, answer, clicks, checked):
    fakes.multiselect_answer = answer
    dialog = show()
    assert dialog.clicks == clicks and dialog.checked() == checked
    (record,) = [d for d in fakes.dialogs if d["kind"] == "window"]
    assert record["options"] == ROWS and record["preselect"] == [1, 3]


def test_the_default_control_gets_no_focus_while_the_list_is_empty(fakes):
    fakes.window_clicks = [("action", 92)]
    dialog = show()
    with pytest.raises(RuntimeError):
        dialog.getFocusId()  # Kodi tried to focus list 100 before onInit filled it
    dialog.setFocusId(100)
    assert dialog.getFocusId() == 100


def test_an_exception_in_a_callback_is_logged_and_the_window_stays_open(fakes):
    class Broken(Recorder):
        def onClick(self, controlId):
            raise ValueError("boom in onClick")

    fakes.window_clicks = [("click", 100, 1), ("click", 201, None)]
    dialog = show(Broken)  # doModal does not raise: Kodi only logs it
    errors = [line for level, line in fakes.log_records if level == 3]  # xbmc.LOGERROR
    assert len(errors) == 2 and all("EXCEPTION Thrown" in e and "boom in onClick" in e for e in errors)
    assert dialog.checked() == [1, 3] and fakes.window_clicks == []  # both clicks reached the open window
