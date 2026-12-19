import os
import xml.etree.ElementTree as ET

import pytest

from vagval.core.overlay import device_settings_only, extract_overlay, merge_overlay

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name):
    with open(os.path.join(FIXTURES, name), "rb") as fh:
        return fh.read()


def settings_of(xml_bytes):
    """id -> (text, default attribute) for every setting in a guisettings document."""
    return {s.get("id"): (s.text, s.get("default")) for s in ET.fromstring(xml_bytes)}


def test_extract_keeps_only_build_choices():
    assert extract_overlay(fixture("guisettings.xml")) == {
        "lookandfeel.skin": "skin.estuary",
        "locale.country": "Australia (24h)",
        "subtitles.languages": "English,Greek",
    }


def test_extract_skips_defaults_and_excluded_settings():
    xml = (
        b'<settings version="2">'
        b'<setting id="a.default" default="true">x</setting>'
        b'<setting id="services.webserverpassword">secret</setting>'
        b'<setting id="a.kept">y</setting>'
        b"</settings>"
    )
    assert extract_overlay(xml) == {"a.kept": "y"}


def test_extract_drops_device_audio_decoders_scalers_and_local_folders():
    xml = (
        b'<settings version="2">'
        b'<setting id="audiooutput.volumesteps">90</setting>'
        b'<setting id="audiooutput.config">2</setting>'
        b'<setting id="videoplayer.usevaapi">false</setting>'
        b'<setting id="videoplayer.hqscalers">20</setting>'
        b'<setting id="pictures.screenshotpath">C:\\Users\\vag\\Pictures\\</setting>'
        b'<setting id="subtitles.custompath">/Users/vag/subs/</setting>'
        b'<setting id="videoplayer.seekdelay">750</setting>'
        b"</settings>"
    )
    assert extract_overlay(xml) == {"videoplayer.seekdelay": "750"}


def test_extract_keeps_empty_value_as_empty_string():
    xml = b'<settings version="2"><setting id="a.cleared" /><setting id="b.cleared"></setting></settings>'
    assert extract_overlay(xml) == {"a.cleared": "", "b.cleared": ""}


def test_extract_rejects_unusable_xml():
    with pytest.raises(ValueError):
        extract_overlay(b"<settings")
    with pytest.raises(ValueError):
        extract_overlay(b'<addon id="x.y" />')


def test_merge_keeps_device_values_and_sets_build_values():
    device = (
        b'<settings version="2"><setting id="audiooutput.audiodevice">COREAUDIO:Mac</setting>'
        b'<setting id="lookandfeel.skin" default="true">skin.estuary</setting></settings>'
    )
    out = ET.fromstring(merge_overlay(device, {"lookandfeel.skin": "skin.arctic.zephyr.2", "locale.country": "Greece"}))
    vals = {s.get("id"): (s.text, s.get("default")) for s in out}
    assert vals["audiooutput.audiodevice"] == ("COREAUDIO:Mac", None)
    assert vals["lookandfeel.skin"] == ("skin.arctic.zephyr.2", None)  # default attr dropped
    assert vals["locale.country"] == ("Greece", None)  # appended


def test_merge_ignores_excluded_ids():
    assert b"secret" not in merge_overlay(None, {"services.webserverpassword": "secret"})


def test_merge_does_not_overwrite_excluded_ids_on_device():
    device = b'<settings version="2"><setting id="services.webserverpassword">mine</setting></settings>'
    out = merge_overlay(device, {"services.webserverpassword": "secret", "videoscreen.resolution": "15"})
    assert settings_of(out) == {"services.webserverpassword": ("mine", None)}


def test_merge_without_existing_file():
    assert ET.fromstring(merge_overlay(None, {"locale.country": "Greece"})).get("version") == "2"


def test_merge_treats_empty_file_as_missing():
    out = merge_overlay(b"  \n", {"locale.country": "Greece"})
    assert settings_of(out) == {"locale.country": ("Greece", None)}


def test_merge_output_starts_with_xml_declaration():
    assert merge_overlay(None, {}).startswith(b'<?xml version="1.0" encoding="utf-8"?>')


def test_merge_empty_overlay_preserves_every_device_setting():
    device = fixture("guisettings.xml")
    assert settings_of(merge_overlay(device, {})) == settings_of(device)


def test_merge_writes_empty_value_as_empty_text():
    out = merge_overlay(b'<settings version="2"><setting id="a.b">old</setting></settings>', {"a.b": ""})
    assert settings_of(out) == {"a.b": (None, None)}
    assert b"old" not in out


def test_merge_keeps_unknown_version_and_other_attributes():
    device = b'<settings version="3"><setting id="a.b" default="true" extra="1">old</setting></settings>'
    out = ET.fromstring(merge_overlay(device, {"a.b": "new"}))
    assert out.get("version") == "3"
    assert out[0].attrib == {"id": "a.b", "extra": "1"}


def test_merge_round_trips_special_and_non_ascii_values():
    value = 'Ελληνικά <&> "x"|{AC44}'
    out = merge_overlay(None, {"locale.country": value})
    assert settings_of(out)["locale.country"] == (value, None)


def test_merge_then_extract_returns_device_choices_plus_overlay():
    overlay = {"lookandfeel.skin": "skin.arctic.zephyr.2", "locale.country": "Greece"}
    expected = extract_overlay(fixture("guisettings.xml"))
    expected.update(overlay)
    assert extract_overlay(merge_overlay(fixture("guisettings.xml"), overlay)) == expected


def test_merge_rejects_unusable_device_file():
    with pytest.raises(ValueError):
        merge_overlay(b"<settings", {"a.b": "c"})
    with pytest.raises(ValueError):
        merge_overlay(b'<addon id="x.y" />', {"a.b": "c"})


def test_device_settings_only_keeps_device_entries_with_their_marks():
    xml = (b'<settings version="2"><setting id="audiooutput.audiodevice">ALSA:hw</setting>'
           b'<setting id="videoscreen.resolution" default="true">16</setting>'
           b'<setting id="locale.language">resource.language.el_gr</setting>'
           b'<setting id="services.webserver">true</setting></settings>')
    out = ET.fromstring(device_settings_only(xml))
    assert [(s.get("id"), s.text, s.get("default")) for s in out] == [
        ("audiooutput.audiodevice", "ALSA:hw", None), ("videoscreen.resolution", "16", "true")]


def test_device_settings_only_of_nothing_is_an_empty_settings_file():
    root = ET.fromstring(device_settings_only(None)); assert (root.tag, root.get("version"), len(root)) == ("settings", "2", 0)


def test_device_settings_only_refuses_unusable_xml():
    with pytest.raises(ValueError): device_settings_only(b"<settings")


def test_device_settings_only_of_nothing_is_exactly_the_declared_empty_file():
    expected = b'<?xml version="1.0" encoding="utf-8"?>\n<settings version="2" />'
    assert device_settings_only(None) == device_settings_only(b"  \n") == expected


def test_device_settings_only_is_laid_out_like_merge_overlay():
    device = (b'<settings version="3"><setting id="audiooutput.audiodevice" extra="1">ALSA:hw</setting>'
              b'<setting id="locale.country">Greece</setting>'
              b'<setting id="videoscreen.resolution" default="true">16</setting></settings>')
    kept = (b'<settings version="3"><setting id="audiooutput.audiodevice" extra="1">ALSA:hw</setting>'
            b'<setting id="videoscreen.resolution" default="true">16</setting></settings>')
    assert device_settings_only(device) == merge_overlay(kept, {})
    assert device_settings_only(device).splitlines()[3] == b'    <setting id="videoscreen.resolution" default="true">16</setting>'


def test_device_settings_only_refuses_a_file_that_is_not_guisettings():
    with pytest.raises(ValueError):
        device_settings_only(b'<addon id="x.y" />')
