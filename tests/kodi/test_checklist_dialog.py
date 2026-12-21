"""The preset checklist dialog (vagval/kodi/ui.py: toggle_checklist, ChecklistDialog, choose_parts) and its skin file
resources/skins/default/1080i/vagval-checklist.xml.

The fake WindowXMLDialog (tests/fakes/xbmcgui.py) loads the controls the XML declares, runs onInit, then plays
STATE.window_clicks; with no script it answers as the multiselect fake did (STATE.multiselect_answer).
"""

import os
import re
import xml.etree.ElementTree as ET

import pytest

import xbmcgui
from fakestate import ADDON_DIR
from vagval.kodi import ui

SKIN = os.path.join(ADDON_DIR, "resources", "skins", "default")
XML = os.path.join(SKIN, "1080i", "vagval-checklist.xml")
MEDIA = os.path.join(SKIN, "media")
MEDIA_FILES = {"vagval-white.png", "vagval-radio-off.png", "vagval-radio-on.png"}

KINDS = ["category", "addon", "category", "addon", "addon", "skin", "language", "subtitles", "kodi_settings", "layout"]
LABELS = ["[B]Live TV[/B] (whole group)", "    AliveGR", "[B]Movies[/B] (whole group)", "    Umbrella", "    Fen",
          "Skin: Confluence", "Language: el_gr", "Subtitles: languages and look", "Kodi settings (2)",
          "Settings of Umbrella"]  # fmt: skip
ALL = list(range(len(KINDS)))
MOVIES, UMBRELLA, FEN = 2, 3, 4
BACK, PREVIOUS_MENU = 92, 10


def windows():
    from fakestate import STATE

    return [d for d in STATE.dialogs if d["kind"] == "window"]


def multiselects():
    from fakestate import STATE

    return [d for d in STATE.dialogs if d["kind"] == "multiselect"]


def choose(clicks, preselect=None):
    from fakestate import STATE

    STATE.window_clicks = list(clicks)
    return ui.choose_parts("Untick what you don't want", LABELS, KINDS, ALL if preselect is None else preselect)


# ---- toggle_checklist ------------------------------------------------------------------------------


def test_unticking_a_category_unticks_its_addon_rows_only():
    states = ui.toggle_checklist([True] * 10, KINDS, MOVIES)
    assert states == [True, True, False, False, False, True, True, True, True, True]


def test_ticking_a_category_ticks_its_addon_rows_only():
    start = [False, False, False, False, False, False, True, False, True, False]
    states = ui.toggle_checklist(start, KINDS, MOVIES)
    assert states == [False, False, True, True, True, False, True, False, True, False]


def test_an_addon_row_flips_and_its_category_stays_ticked_while_another_addon_is():
    states = ui.toggle_checklist([True] * 10, KINDS, UMBRELLA)
    assert states == [True, True, True, False, True, True, True, True, True, True]


def test_the_last_ticked_addon_of_a_group_unticks_its_category():
    start = [True, True, True, False, True, True, True, True, True, True]
    states = ui.toggle_checklist(start, KINDS, FEN)
    assert states[MOVIES:FEN + 1] == [False, False, False] and states[:MOVIES] == [True, True]


def test_ticking_an_addon_of_an_unticked_group_ticks_its_category():
    start = [True] * 10
    start[MOVIES:FEN + 1] = [False, False, False]
    states = ui.toggle_checklist(start, KINDS, FEN)
    assert states[MOVIES:FEN + 1] == [True, False, True]


@pytest.mark.parametrize("index", [5, 6, 7, 8, 9])  # skin, language, subtitles, kodi_settings, layout
def test_the_other_rows_toggle_alone(index):
    states = ui.toggle_checklist([True] * 10, KINDS, index)
    assert states == [n != index for n in range(10)]
    assert ui.toggle_checklist(states, KINDS, index) == [True] * 10


def test_a_category_without_addon_rows_toggles_alone():
    assert ui.toggle_checklist([True, True], ["category", "skin"], 0) == [False, True]


def test_toggle_leaves_the_states_it_was_given_alone():
    start = [True] * 10
    ui.toggle_checklist(start, KINDS, MOVIES)
    assert start == [True] * 10


# ---- ChecklistDialog, through the fake WindowXMLDialog ---------------------------------------------------


def test_the_dialog_shows_the_heading_and_every_row_ticked(fakes):
    assert choose([("click", 201, None)]) == ALL
    (window,) = windows()
    assert window["xml"] == "vagval-checklist.xml" and window["heading"] == "Untick what you don't want"
    assert window["options"] == LABELS and window["preselect"] == ALL
    assert multiselects() == []


def test_the_dialog_starts_from_the_preselection(fakes):
    assert choose([("click", 201, None)], preselect=[6, 8]) == [6, 8]
    assert windows()[0]["preselect"] == [6, 8]


def test_clicking_a_category_unticks_its_addon_rows(fakes):
    assert choose([("click", 100, MOVIES), ("click", 201, None)]) == [0, 1, 5, 6, 7, 8, 9]


def test_clicking_an_addon_row_flips_only_it(fakes):
    assert choose([("click", 100, UMBRELLA), ("click", 201, None)]) == [n for n in ALL if n != UMBRELLA]


def test_a_second_click_ticks_the_row_again(fakes):
    assert choose([("click", 100, 6), ("click", 100, 6), ("click", 201, None)]) == ALL


def test_cancel_returns_none(fakes):
    assert choose([("click", 100, MOVIES), ("click", 202, None)]) is None


@pytest.mark.parametrize("action", [BACK, PREVIOUS_MENU])
def test_back_and_the_previous_menu_return_none(fakes, action):
    assert choose([("click", 100, MOVIES), ("action", action)]) is None


def test_a_click_refreshes_the_rows_in_place_and_keeps_the_focus(fakes):
    fakes.window_clicks = [("click", 100, MOVIES)]  # the window stays open: doModal returns when the script ends
    dialog = ui.ChecklistDialog(ui.CHECKLIST_XML, ui.ADDON_FOLDER, "default", "1080i")
    dialog.set_rows("Heading", LABELS, KINDS, ALL)
    dialog.doModal()
    listing = dialog.getControl(100)
    assert listing.calls == [("reset",), ("addItems", 10)]  # filled once by onInit, never rebuilt
    assert listing.getSelectedPosition() == MOVIES
    checked = [listing.getListItem(n).getProperty("checked") for n in ALL]
    assert checked == ["true", "true", "false", "false", "false", "true", "true", "true", "true", "true"]
    assert dialog.result is None


def test_the_list_has_the_focus_after_oninit(fakes):
    """Kodi focuses <defaultcontrol> before onInit runs, while list 100 is still empty, so onInit focuses it."""
    fakes.window_clicks = [("click", 100, MOVIES)]
    dialog = ui.ChecklistDialog(ui.CHECKLIST_XML, ui.ADDON_FOLDER, "default", "1080i")
    dialog.set_rows("Heading", LABELS, KINDS, ALL)
    dialog.doModal()
    assert dialog.getFocusId() == 100 and not dialog.failed


# ---- choose_parts falls back to Kodi's list ----------------------------------------------------------------


def test_choose_parts_falls_back_to_multiselect_when_the_dialog_cannot_be_made(fakes, monkeypatch, tmp_path):
    monkeypatch.setattr(ui, "ADDON_FOLDER", str(tmp_path))  # no skins/ there: Kodi raises "XML File ... missing"
    fakes.multiselect_answer = [6, 8]
    assert choose([]) == [6, 8]
    (shown,) = multiselects()
    assert shown["heading"] == "Untick what you don't want" and shown["options"] == LABELS
    assert shown["preselect"] == ALL and windows() == []
    warnings = [line for level, line in fakes.log_records if level == 2]  # xbmc.LOGWARNING
    assert any("checklist" in line and "Traceback" in line and "XML File" in line for line in warnings), warnings


def test_choose_parts_fallback_cancelled_is_none(fakes, monkeypatch, tmp_path):
    monkeypatch.setattr(ui, "ADDON_FOLDER", str(tmp_path))
    fakes.multiselect_answer = None
    assert choose([]) is None


@pytest.mark.parametrize("answer", [[7], None])
def test_an_exception_in_oninit_falls_back_to_multiselect(fakes, monkeypatch, answer):
    def broken(self, items):
        raise RuntimeError("the list refused its items")

    monkeypatch.setattr(xbmcgui.ControlList, "addItems", broken)
    fakes.multiselect_answer = answer
    assert choose([]) == answer
    assert len(windows()) == 1 and len(multiselects()) == 1
    errors = [line for level, line in fakes.log_records if level == 3]  # xbmc.LOGERROR
    assert any("onInit" in line and "Traceback" in line and "the list refused its items" in line for line in errors)
    assert not any("EXCEPTION Thrown" in line for line in errors)  # the dialog caught it: Kodi saw none


@pytest.mark.parametrize("answer", [[7], None])
def test_an_exception_in_onclick_falls_back_to_multiselect(fakes, monkeypatch, answer):
    def broken(states, kinds, index):
        raise ValueError("cannot toggle")

    monkeypatch.setattr(ui, "toggle_checklist", broken)
    fakes.multiselect_answer = answer
    assert choose([("click", 100, MOVIES), ("click", 201, None)]) == answer
    assert len(windows()) == 1 and len(multiselects()) == 1
    errors = [line for level, line in fakes.log_records if level == 3]
    assert any("onClick" in line and "Traceback" in line and "cannot toggle" in line for line in errors)


def test_choose_parts_falls_back_when_showing_the_dialog_raises(fakes, monkeypatch):
    def broken(self):
        raise RuntimeError("the window could not be shown")

    monkeypatch.setattr(ui.ChecklistDialog, "doModal", broken)
    fakes.multiselect_answer = [7]
    assert choose([]) == [7] and len(multiselects()) == 1


# ---- the skin file --------------------------------------------------------------------------------------


def controls():
    return {int(c.get("id")): c for c in ET.parse(XML).getroot().iter("control") if c.get("id")}


def test_the_xml_is_where_the_dialog_looks_for_it():
    assert os.path.isfile(os.path.join(ui.ADDON_FOLDER, "resources", "skins", "default", "1080i", ui.CHECKLIST_XML))
    assert os.path.normcase(os.path.join(ui.ADDON_FOLDER, "resources")) == os.path.normcase(
        os.path.join(ADDON_DIR, "resources"))  # fmt: skip


def test_the_xml_has_the_controls_the_dialog_uses_with_their_navigation():
    root = ET.parse(XML).getroot()
    default = root.find("defaultcontrol")
    assert root.tag == "window" and default.text == "100" and default.get("always") == "true"
    found = controls()
    assert {i: c.get("type") for i, c in found.items()} == {1: "label", 100: "list", 201: "button", 202: "button"}

    def nav(control_id, direction):
        return found[control_id].findtext(direction)

    assert nav(100, "onright") == "201" and nav(100, "ondown") == "201"
    assert nav(201, "ondown") == "202" and nav(202, "onup") == "201"
    assert nav(201, "onleft") == "100" and nav(202, "onleft") == "100"
    assert found[201].findtext("label") == "$LOCALIZE[186]" and found[202].findtext("label") == "$LOCALIZE[222]"


def test_the_rows_show_a_filled_or_an_empty_round_button_by_the_checked_property():
    listing = controls()[100]
    for layout in ("itemlayout", "focusedlayout"):
        images = {img.findtext("texture"): img.findtext("visible") for img in listing.find(layout).iter("control")
                  if img.get("type") == "image" and "radio" in (img.findtext("texture") or "")}  # fmt: skip
        assert images == {
            "vagval-radio-on.png": "String.IsEqual(ListItem.Property(checked),true)",
            "vagval-radio-off.png": "!String.IsEqual(ListItem.Property(checked),true)",
        }
        assert any(label.findtext("label") == "$INFO[ListItem.Label]" for label in listing.find(layout).iter("control"))


def test_the_xml_uses_only_its_own_three_images_and_the_fonts_every_skin_has():
    root = ET.parse(XML).getroot()
    textures = {el.text.strip() for el in root.iter() if el.tag.startswith("texture") and (el.text or "").strip()}
    assert textures == MEDIA_FILES
    assert all(os.path.isfile(os.path.join(MEDIA, name)) for name in textures)
    assert {el.text.strip() for el in root.iter("font")} == {"font13", "font14"}


def test_the_xml_colours_are_hex():
    root = ET.parse(XML).getroot()
    colours = [el.get("colordiffuse") for el in root.iter() if el.get("colordiffuse") is not None]
    colours += [el.text.strip() for el in root.iter() if el.tag.endswith("color") or el.tag == "colordiffuse"]
    assert colours and all(re.fullmatch(r"[0-9A-F]{8}", colour) for colour in colours), colours
