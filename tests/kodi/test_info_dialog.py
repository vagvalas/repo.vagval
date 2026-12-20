"""The information dialog (vagval/kodi/ui.py: InfoDialog, show_info) and its skin file
resources/skins/default/1080i/vagval-info.xml.

The fake WindowXMLDialog (tests/fakes/xbmcgui.py) loads the controls the XML declares, runs onInit, records the dialog
as {"kind": "info", ...}, then plays STATE.window_clicks; with no script it answers from the yes/no answers: True
clicks the first button (201), False the second (202). A dialog whose second button is hidden is answered with the
first one and takes no yes/no answer, as an ok dialog takes none.
"""

import os
import re
import xml.etree.ElementTree as ET

import pytest

import xbmcgui
from fakestate import ADDON_DIR
from vagval.kodi import ui

SKIN = os.path.join(ADDON_DIR, "resources", "skins", "default")
XML = os.path.join(SKIN, "1080i", "vagval-info.xml")
MEDIA = os.path.join(SKIN, "media")
BACK, PREVIOUS_MENU = 92, 10
CR = "[CR]"
LEFT = ["Fen", "Seren", "Umbrella", "Twilight", "AliveGR", "TheCrew", "a4kSubtitles"]


def infos():
    from fakestate import STATE

    return [d for d in STATE.dialogs if d["kind"] == "info"]


def kind(name):
    from fakestate import STATE

    return [d for d in STATE.dialogs if d["kind"] == name]


def ask(secondary="Cancel", focus_secondary=False, left=("Fen", "Seren"), right=("Skin: Confluence",)):
    return ui.show_info("Heading", "What happens." + CR + "Kodi closes.", "Left (2)", list(left), "Right", list(right),
                        "Continue", secondary, focus_secondary=focus_secondary)


# ---- show_info, through the fake WindowXMLDialog ------------------------------------------------------------


def test_the_dialog_shows_the_heading_summary_columns_and_buttons(fakes):
    fakes.yesno_answers([True])
    assert ask() is True
    assert infos() == [{
        "kind": "info", "xml": "vagval-info.xml", "heading": "Heading", "summary": "What happens.[CR]Kodi closes.",
        "left_title": "Left (2)", "left": ["Fen", "Seren"], "right_title": "Right", "right": ["Skin: Confluence"],
        "buttons": ["Continue", "Cancel"], "focus": 201,
    }]  # fmt: skip
    assert kind("yesno") == [] and kind("ok") == []


def test_the_second_button_answers_false(fakes):
    fakes.yesno_answers([False])
    assert ask() is False


@pytest.mark.parametrize("action", [BACK, PREVIOUS_MENU])
def test_back_and_the_previous_menu_answer_none(fakes, action):
    fakes.window_clicks = [("action", action)]
    assert ask() is None


def test_a_click_on_a_list_answers_nothing(fakes):
    fakes.window_clicks = [("click", 110, 1), ("click", 120, 0), ("click", 202, None)]
    assert ask() is False


def test_a_destructive_question_focuses_the_second_button(fakes):
    fakes.yesno_answers([False])
    assert ask(focus_secondary=True) is False
    assert infos()[0]["focus"] == 202


def test_a_column_without_items_says_nothing_is_there(fakes):
    ask(left=(), right=())
    assert (infos()[0]["left"], infos()[0]["right"]) == (["(nothing)"], ["(nothing)"])


def test_a_column_without_a_title_is_hidden(fakes):
    ui.show_info("Heading", "", "Installed (1)", ["Fen"], "", [], "Close")
    shown = infos()[0]
    assert (shown["right_title"], shown["right"]) == ("", []) and shown["summary"] == ""
    assert (shown["left_title"], shown["left"]) == ("Installed (1)", ["Fen"])


def test_with_one_button_the_second_is_hidden_and_takes_no_yes_no_answer(fakes):
    fakes.yesno_answers([False])
    assert ask(secondary=None) is True
    assert infos()[0]["buttons"] == ["Continue"] and infos()[0]["focus"] == 201
    assert fakes.next_yesno() is False  # the answer is still there for the next question


def test_a_hidden_second_button_cannot_be_clicked(fakes):
    fakes.window_clicks = [("click", 202, None), ("click", 201, None)]
    assert ask(secondary=None) is True


def test_oninit_fills_the_lists_once_and_focuses_after_filling(fakes):
    fakes.window_clicks = [("click", 110, 0)]  # the window stays open: doModal returns when the script ends
    dialog = ui.InfoDialog(ui.INFO_XML, ui.ADDON_FOLDER, "default", "1080i")
    dialog.set_content("Heading", "Summary", [("Left", ["a", "b"]), ("Right", ["c"])], "Continue", "Cancel", True)
    dialog.doModal()
    assert dialog.getControl(110).calls == [("reset",), ("addItems", 2)]
    assert dialog.getControl(120).calls == [("reset",), ("addItems", 1)]
    assert dialog.getFocusId() == 202 and dialog.result is None and not dialog.failed


# ---- show_info falls back to Kodi's own dialogs ---------------------------------------------------------------


SHORT = CR.join(["What happens.", "Kodi closes.",
                 "Left (2): Fen, Seren, Umbrella, Twilight, AliveGR, \u2026 (+2)", "Right: Skin: Confluence"])


@pytest.mark.parametrize("answer", [True, False])
def test_a_dialog_that_cannot_be_made_asks_with_kodis_yes_no_in_short(fakes, monkeypatch, tmp_path, answer):
    monkeypatch.setattr(ui, "ADDON_FOLDER", str(tmp_path))  # no skins/ there: Kodi raises "XML File ... missing"
    fakes.yesno_answers([answer])
    assert ask(left=LEFT) is answer
    assert infos() == [] and kind("yesno") == [{
        "kind": "yesno", "heading": "Heading", "message": SHORT, "yeslabel": "Continue", "nolabel": "Cancel"}]
    warnings = [line for level, line in fakes.log_records if level == 2]  # xbmc.LOGWARNING
    assert any("information dialog" in line and "Traceback" in line and "XML File" in line for line in warnings)


def test_the_fallback_counts_the_helpers_in_what_it_leaves_out(fakes, monkeypatch, tmp_path):
    """A column that ends with the S.HELPERS line: its helpers count in "(+n)", the line itself does not."""
    monkeypatch.setattr(ui, "ADDON_FOLDER", str(tmp_path))
    fakes.yesno_answers([False])
    left = LEFT + ["+ 7 helper addons (libraries, scrapers, artwork)"]  # 7 named + 7 helpers
    right = ["Fen", "+ 2 helper addons (libraries, scrapers, artwork)"]
    assert ui.show_info("Heading", "", "Removed (14)", left, "Stays (3)", right, "Continue", "Cancel") is False
    assert [d["message"] for d in kind("yesno")] == [CR.join([
        "Removed (14): Fen, Seren, Umbrella, Twilight, AliveGR, \u2026 (+9)",  # 2 named + 7 helpers left out
        "Stays (3): Fen, + 2 helper addons (libraries, scrapers, artwork)",  # nothing left out: the line as it is
    ])]  # fmt: skip


def test_with_one_button_the_fallback_is_an_ok_dialog(fakes, monkeypatch, tmp_path):
    monkeypatch.setattr(ui, "ADDON_FOLDER", str(tmp_path))
    assert ui.show_info("Heading", "", "Installed (0)", [], "", [], "Close") is True
    assert kind("ok") == [{"kind": "ok", "heading": "Heading", "message": "Installed (0): (nothing)"}]


def test_an_exception_in_oninit_falls_back_to_kodis_yes_no(fakes, monkeypatch):
    def broken(self, text):
        raise RuntimeError("the textbox refused its text")

    monkeypatch.setattr(xbmcgui.ControlTextBox, "setText", broken)
    fakes.yesno_answers([True])
    assert ask(left=LEFT) is True
    assert len(infos()) == 1 and [d["message"] for d in kind("yesno")] == [SHORT]
    errors = [line for level, line in fakes.log_records if level == 3]  # xbmc.LOGERROR
    assert any("onInit" in line and "Traceback" in line and "the textbox refused its text" in line for line in errors)
    assert not any("EXCEPTION Thrown" in line for line in errors)  # the dialog caught it: Kodi saw none


def test_an_exception_in_onclick_falls_back_to_kodis_yes_no(fakes, monkeypatch):
    real_close, calls = ui.InfoDialog.close, []

    def close_fails_once(self):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the window would not close")
        real_close(self)

    monkeypatch.setattr(ui.InfoDialog, "close", close_fails_once)
    fakes.yesno_answers([True, False])  # Continue in the dialog (its close fails), then No in Kodi's yes/no
    assert ask() is False
    assert len(infos()) == 1 and len(kind("yesno")) == 1
    errors = [line for level, line in fakes.log_records if level == 3]
    assert any("onClick" in line and "Traceback" in line and "would not close" in line for line in errors)


def test_a_dialog_that_cannot_be_shown_falls_back(fakes, monkeypatch):
    def broken(self):
        raise RuntimeError("the window could not be shown")

    monkeypatch.setattr(ui.InfoDialog, "doModal", broken)
    fakes.yesno_answers([False])
    assert ask() is False and len(kind("yesno")) == 1


# ---- the skin file --------------------------------------------------------------------------------------------


def controls():
    return {int(c.get("id")): c for c in ET.parse(XML).getroot().iter("control") if c.get("id")}


def test_the_xml_is_where_the_dialog_looks_for_it():
    assert os.path.isfile(os.path.join(ui.ADDON_FOLDER, "resources", "skins", "default", "1080i", ui.INFO_XML))


def test_the_xml_has_the_controls_the_dialog_uses_with_their_navigation():
    root = ET.parse(XML).getroot()
    default = root.find("defaultcontrol")
    assert root.tag == "window" and default.text == "202" and default.get("always") == "true"
    found = controls()
    assert {i: c.get("type") for i, c in found.items()} == {
        1: "label", 3: "textbox", 61: "scrollbar", 111: "label", 110: "list", 121: "label", 120: "list",
        201: "button", 202: "button",
    }  # fmt: skip

    def nav(control_id, direction):
        return found[control_id].findtext(direction)

    def ups(control_id):
        return [(up.get("condition"), up.text) for up in found[control_id].findall("onup")]

    assert (nav(110, "onright"), nav(120, "onleft")) == ("120", "110")  # the lists: left and right between them
    assert nav(110, "ondown") == nav(120, "ondown") == "201"  # down to the buttons (201 is always shown)
    assert nav(201, "onleft") == nav(201, "onright") == "202" and nav(202, "onleft") == nav(202, "onright") == "201"
    # up: to the summary's scrollbar while it is shown (the summary overflows), else from the buttons to the list
    assert ups(201) == ups(202) == [("Control.IsVisible(61)", "61"), (None, "110")]
    assert ups(110) == ups(120) == [("Control.IsVisible(61)", "61")]
    assert nav(61, "ondown") == "110" and nav(61, "onup") is None  # down at its end: back to the list
    assert found[3].find("autoscroll") is None  # the summary never scrolls away by itself
    assert all(found[i].findtext("label") is None for i in (1, 3, 111, 121, 201, 202))  # Python sets every text


def test_the_summary_scrolls_with_its_own_scrollbar_only_when_it_overflows():
    found = controls()
    textbox, bar = found[3], found[61]
    assert textbox.findtext("pagecontrol") == "61" and int(textbox.findtext("height")) >= 300
    assert bar.findtext("showonepage") == "false" and bar.findtext("orientation") == "vertical"
    assert (bar.findtext("top"), bar.findtext("height")) == (textbox.findtext("top"), textbox.findtext("height"))
    assert int(bar.findtext("left")) >= int(textbox.findtext("left")) + int(textbox.findtext("width"))
    textures = {el.tag: el.text for el in bar if el.tag.startswith("texture")}
    assert {"texturesliderbackground", "texturesliderbar", "texturesliderbarfocus"} <= set(textures)
    assert set(textures.values()) == {"vagval-white.png"} and all(el.get("colordiffuse") for el in bar
                                                                  if el.tag.startswith("texture"))  # fmt: skip


def test_nothing_overlaps_from_the_summary_down_to_the_buttons():
    found = controls()

    def box(control_id):
        c = found[control_id]
        return int(c.findtext("top")), int(c.findtext("top")) + int(c.findtext("height"))

    for title, rows in ((111, 110), (121, 120)):
        assert box(3)[1] < box(title)[0] and box(title)[1] <= box(rows)[0] and box(rows)[1] < box(201)[0]
        assert (box(rows)[1] - box(rows)[0]) % 48 == 0  # whole rows of 48
    assert box(201) == box(202) and box(201)[1] <= 920


@pytest.mark.parametrize("list_id", [110, 120])
def test_each_list_shows_its_labels_and_a_focus_bar_only_while_it_has_the_focus(list_id):
    listing = controls()[list_id]
    for layout in ("itemlayout", "focusedlayout"):
        assert listing.find(layout).get("height") == "48"
        labels = [c for c in listing.find(layout).iter("control") if c.get("type") == "label"]
        assert [c.findtext("label") for c in labels] == ["$INFO[ListItem.Label]"]
    assert listing.find("itemlayout").find("control").findtext("scroll") is None
    focused = listing.find("focusedlayout")
    assert [c.findtext("scroll") for c in focused.iter("control") if c.get("type") == "label"] == ["true"]
    bars = [c.findtext("visible") for c in focused.iter("control") if c.get("type") == "image"]
    assert bars == ["Control.HasFocus(%d)" % list_id]


def test_the_xml_uses_only_the_white_image_and_the_fonts_every_skin_has():
    root = ET.parse(XML).getroot()
    textures = {el.text.strip() for el in root.iter() if el.tag.startswith("texture") and (el.text or "").strip()}
    assert textures == {"vagval-white.png"} and os.path.isfile(os.path.join(MEDIA, "vagval-white.png"))
    assert {el.text.strip() for el in root.iter("font")} == {"font13", "font14"}
    assert controls()[1].findtext("font") == "font14" and controls()[3].findtext("font") == "font13"


def test_the_xml_colours_are_hex():
    root = ET.parse(XML).getroot()
    colours = [el.get("colordiffuse") for el in root.iter() if el.get("colordiffuse") is not None]
    colours += [el.text.strip() for el in root.iter() if el.tag.endswith("color") or el.tag == "colordiffuse"]
    assert colours and all(re.fullmatch(r"[0-9A-F]{8}", colour) for colour in colours), colours


def test_the_panel_is_centred_on_a_1080_screen():
    root = ET.parse(XML).getroot()
    left, top = int(root.findtext("coordinates/left")), int(root.findtext("coordinates/top"))
    panel = next(c for c in root.iter("control") if c.get("type") == "image")
    width, height = int(panel.findtext("width")), int(panel.findtext("height"))
    assert (left * 2 + width, top * 2 + height) == (1920, 1080)
