"""strings.po of the wizard in English and Greek (pure: no Kodi modules)."""

import os
import re
import xml.etree.ElementTree as ET
from typing import Dict, Tuple

ADDON = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "matrix", "plugin.program.vagval"
)
LANGUAGE = os.path.join(ADDON, "resources", "language")
EN = os.path.join(LANGUAGE, "resource.language.en_gb", "strings.po")
EL = os.path.join(LANGUAGE, "resource.language.el_gr", "strings.po")
SETTINGS_XML = os.path.join(ADDON, "resources", "settings.xml")


def po(path: str) -> Dict[int, Tuple[str, str]]:
    """{id: (msgid, msgstr)} of a .po file (one line per field, as the wizard writes them)."""
    out = {}  # type: Dict[int, Tuple[str, str]]
    sid = msgid = None
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\n")
            if line.startswith('msgctxt "#'):
                sid = int(line[len('msgctxt "#'):-1])
            elif line.startswith("msgid ") and sid is not None:
                msgid = line[len("msgid \""):-1].replace('\\"', '"')
            elif line.startswith("msgstr ") and sid is not None:
                out[sid] = (msgid or "", line[len("msgstr \""):-1].replace('\\"', '"'))
                sid = msgid = None
    return out


def test_greek_has_every_english_string():
    assert set(po(EL)) == set(po(EN))


def test_every_greek_string_is_translated_and_matches_its_english_msgid():
    for sid, (msgid, msgstr) in po(EL).items():
        assert msgstr.strip() and msgid == po(EN)[sid][0], sid


def test_greek_keeps_the_fields_of_each_string():
    for sid, (msgid, msgstr) in po(EL).items():
        assert sorted(re.findall(r"{(\w+)}", msgid)) == sorted(re.findall(r"{(\w+)}", msgstr)), sid


def test_settings_xml_has_the_repository_check_and_the_preset_list_address():
    settings = ET.parse(SETTINGS_XML).getroot()
    assert [s.get("id") for s in settings.iter("setting")] == ["repo_check", "presets_url"]
    assert settings.find(".//setting[@id='presets_url']/default").text == "https://vagval.com/repo.vagval/presets/presets.json"
