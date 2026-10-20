"""Fake xbmcgui: dialogs are recorded in STATE.dialogs and answered from STATE.yesno_answer."""

from fakestate import STATE


class Dialog:
    def yesno(self, heading, message, nolabel="", yeslabel="", autoclose=0, defaultbutton=0):
        STATE.dialogs.append(
            {"kind": "yesno", "heading": heading, "message": message, "nolabel": nolabel, "yeslabel": yeslabel}
        )
        return STATE.yesno_answer

    def ok(self, heading, message):
        STATE.dialogs.append({"kind": "ok", "heading": heading, "message": message})
        return True

    def notification(self, heading, message, icon="", time=5000, sound=True):
        STATE.dialogs.append({"kind": "notification", "heading": heading, "message": message})
        return True
