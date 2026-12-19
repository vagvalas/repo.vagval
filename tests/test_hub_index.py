import hashlib
import xml.etree.ElementTree as ET

import pytest

from hub_fakes import *  # noqa: F401,F403  (path setup)
from hublib.feeds import parse_index
from hublib.index import InvalidIndex, render_index, validate_index, md5_hex, write_index, read_index


def test_render_index_sorted_and_path_inserted():
    e = parse_index(index_xml(addon_xml("z.addon", "1.0"), addon_xml("a.addon", "1.0")))
    e["a.addon"].path = "a.addon-1.0.zip"
    out = render_index(e.values())
    assert out.startswith(b'<?xml version="1.0" encoding="UTF-8"?>\n<addons>\n')
    assert out.endswith(b"</addons>\n")
    assert out.index(b'id="a.addon"') < out.index(b'id="z.addon"')
    root = ET.fromstring(out)
    a = [x for x in root.findall("addon") if x.get("id") == "a.addon"][0]
    ext = a.find("extension[@point='xbmc.addon.metadata']")
    assert ext[0].tag == "path" and ext[0].text == "a.addon-1.0.zip"
    assert e["a.addon"].element.find(".//path") is None  # input not mutated


def test_render_index_creates_metadata_extension_when_absent():
    e = parse_index(index_xml(b'<addon id="x" version="1"/>'))
    e["x"].path = "x-1.zip"
    root = ET.fromstring(render_index(e.values()))
    assert root.find("addon/extension[@point='xbmc.addon.metadata']/path").text == "x-1.zip"


def test_render_index_greek_and_bom_stable():
    e = parse_index(b"\xef\xbb\xbf" + index_xml(addon_xml("plugin.video.alivegr", "3.0.0~beta8", summary="Ελληνική τηλεόραση")))
    out1 = render_index(e.values())
    out2 = render_index(parse_index(out1).values())
    assert out1 == out2 and "Ελληνική τηλεόραση".encode("utf-8") in out1


def test_validate_index_accepts_rendered():
    validate_index(render_index(parse_index(index_xml(addon_xml("a", "1"))).values()))


def test_validate_index_rejects():
    for bad in [b"<html/>", b"<addons><addon version='1'/></addons>",
                b"<addons><addon id='a'/></addons>", b"not xml"]:
        with pytest.raises(InvalidIndex):
            validate_index(bad)


def test_write_index_only_on_change(tmp_path):
    assert write_index(str(tmp_path), "d", b"<addons/>\n") is True
    assert (tmp_path / "d" / "addons.xml.md5").read_text() == hashlib.md5(b"<addons/>\n").hexdigest()
    assert write_index(str(tmp_path), "d", b"<addons/>\n") is False
    assert write_index(str(tmp_path), "d", b"<addons>\n</addons>\n") is True
    assert md5_hex(b"x") == hashlib.md5(b"x").hexdigest()


def test_read_index_missing_is_none(tmp_path):
    assert read_index(str(tmp_path), "nope") is None


def test_read_index_roundtrip(tmp_path):
    data = render_index(parse_index(index_xml(addon_xml("a", "1"))).values())
    write_index(str(tmp_path), "d", data)
    assert list(read_index(str(tmp_path), "d")) == ["a"]


def test_render_parse_render_stable_with_path():
    e = parse_index(index_xml(addon_xml("a", "1")))
    e["a"].path = "a-1.zip"
    out1 = render_index(e.values())
    back = parse_index(out1)
    assert back["a"].path == "a-1.zip"
    out2 = render_index(back.values())
    assert out1 == out2 and out2.count(b"<path>") == 1


def test_write_read_render_stable_with_path(tmp_path):
    e = parse_index(index_xml(addon_xml("a", "1")))
    e["a"].path = "a-1.zip"
    out1 = render_index(e.values())
    write_index(str(tmp_path), "d", out1)
    back = read_index(str(tmp_path), "d")
    assert back["a"].path == "a-1.zip"
    assert render_index(back.values()) == out1


def test_write_index_heals_missing_or_stale_md5(tmp_path):
    write_index(str(tmp_path), "d", b"<addons/>\n")
    md5 = tmp_path / "d" / "addons.xml.md5"
    md5.unlink()
    assert write_index(str(tmp_path), "d", b"<addons/>\n") is True
    assert md5.read_text() == hashlib.md5(b"<addons/>\n").hexdigest()
    md5.write_text("deadbeef")
    assert write_index(str(tmp_path), "d", b"<addons/>\n") is True
    assert md5.read_text() == hashlib.md5(b"<addons/>\n").hexdigest()
    assert write_index(str(tmp_path), "d", b"<addons/>\n") is False


def test_render_index_empty():
    out = render_index([])
    assert out == b'<?xml version="1.0" encoding="UTF-8"?>\n<addons>\n</addons>\n'
    validate_index(out)
