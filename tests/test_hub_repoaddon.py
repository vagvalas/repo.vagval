import os
import xml.etree.ElementTree as ET

from hub_fakes import *  # noqa: F401,F403
from hublib.config import HubDir
from hublib.repoaddon import PUBLIC_BASE, render_repository_addon

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "hub", "repository_addon_1.5.xml")
HUB = "https://vagval.com/repo.vagval/hub/"


def _current():
    with open(FIXTURE, "rb") as f:
        return f.read()


def _dirs():
    return [
        HubDir("umbrella-omega-omega", "umbrella", "omega", "omega",
               "20.90.0", "21.89.99", "https://up.example/omega/"),
        HubDir("umbrella-matrix-matrix", "umbrella", "matrix", "matrix",
               "19.0.0", None, "https://up.example/matrix/"),
    ]


def _render(dirs=None, local_base=None, current=None):
    return render_repository_addon(
        current if current is not None else _current(),
        _dirs() if dirs is None else dirs, HUB, "1.5", local_base)


def _root(data):
    return ET.fromstring(data)


def _repo_ext(root):
    return root.find("extension[@point='xbmc.addon.repository']")


def test_render_keeps_own_dirs_and_appends_hub_dirs():
    root = _root(_render())
    dirs = _repo_ext(root).findall("dir")
    assert len(dirs) == 5
    assert [d.find("info").text for d in dirs[:3]] == [
        PUBLIC_BASE + "repo/zips/addons.xml",
        PUBLIC_BASE + "leia/zips/addons.xml",
        PUBLIC_BASE + "matrix/zips/addons.xml",
    ]
    assert dirs[1].get("minversion") == "18.0.0"
    assert dirs[1].get("maxversion") == "18.9.9"
    assert dirs[1].find("info").get("compressed") == "false"  # kept as-is
    d = dirs[3]
    assert d.attrib == {"minversion": "20.90.0", "maxversion": "21.89.99"}
    assert d.find("info").text == HUB + "umbrella-omega-omega/addons.xml"
    assert d.find("checksum").text == HUB + "umbrella-omega-omega/addons.xml.md5"
    assert d.find("datadir").text == "https://up.example/omega/"
    assert d.find("info").attrib == {} and d.find("datadir").attrib == {}
    assert d.find("hashes") is None
    assert [c.tag for c in d] == ["info", "checksum", "datadir"]
    assert dirs[4].attrib == {"minversion": "19.0.0"}


def test_render_replaces_previous_hub_dirs():
    first = _render()
    second = render_repository_addon(first, _dirs()[1:], HUB, "1.5")
    infos = [d.find("info").text for d in _repo_ext(_root(second)).findall("dir")]
    hub_infos = [i for i in infos if i.startswith(HUB)]
    assert hub_infos == [HUB + "umbrella-matrix-matrix/addons.xml"]
    assert len(infos) == 4


def test_render_sets_name_and_version():
    root = _root(render_repository_addon(_current(), _dirs(), HUB, "1.6"))
    assert root.get("version") == "1.6"
    assert root.get("name") == "VagVal Hub"
    assert root.get("id") == "repository.vagval"
    assert _repo_ext(root).get("name") == "VagVal Hub"
    meta = root.find("extension[@point='xbmc.addon.metadata']")
    assert meta.find("summary").text == "VagVal Hub"
    assert meta.find("description").text == "Ta panta ola"
    assert meta.find("assets/icon").text == "icon.png"


def test_render_creates_missing_summary():
    cur = _current().replace(b"<summary>VagVal Repo</summary>", b"")
    root = _root(_render(current=cur))
    meta = root.find("extension[@point='xbmc.addon.metadata']")
    assert meta.find("summary").text == "VagVal Hub"


def test_render_local_base_rewrites_only_our_urls():
    lb = "http://192.168.1.10:8000/"
    root = _root(_render(local_base=lb))
    dirs = _repo_ext(root).findall("dir")
    for d in dirs:
        assert d.find("info").text.startswith(lb)
        assert d.find("checksum").text.startswith(lb)
    assert dirs[0].find("datadir").text == lb + "repo/zips/"
    assert dirs[3].find("info").text == lb + "hub/umbrella-omega-omega/addons.xml"
    assert dirs[3].find("datadir").text == "https://up.example/omega/"


def test_render_output_format_and_idempotence():
    out = _render()
    assert out.startswith(
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<addon ')
    assert out.endswith(b"</addon>\n")
    assert b"\n    <extension " in out
    assert b"\n        <dir" in out
    assert b"\n            <info" in out
    assert render_repository_addon(out, _dirs(), HUB, "1.5") == out


def test_render_fallback_indent_matches_et_indent(monkeypatch):
    expected = _render()
    monkeypatch.delattr(ET, "indent", raising=False)
    assert _render() == expected
