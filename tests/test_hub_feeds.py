import gzip

import pytest

from hub_fakes import *  # noqa: F401,F403  (path setup)
from hublib.feeds import (Requirement, FeedError, parse_index, parse_addon_xml,
                          newest_zip, addon_xml_from_zip)


def test_parse_index_reads_requires_and_optional():
    data = index_xml(addon_xml("plugin.video.a", "1.0.0", requires=[("script.module.b", "2.0.0", False), ("plugin.video.youtube", None, True)]))
    e = parse_index(data)["plugin.video.a"]
    assert e.version == "1.0.0"
    assert e.requires == [Requirement("script.module.b", "2.0.0", False), Requirement("plugin.video.youtube", None, True)]


def test_parse_index_gzip_bom_and_path():
    raw = b"\xef\xbb\xbf" + index_xml(addon_xml("plugin.video.fen", "4.0.50", path="plugin.video.fen-4.0.50.zip"))
    e = parse_index(gzip.compress(raw))["plugin.video.fen"]
    assert e.path == "plugin.video.fen-4.0.50.zip"
    assert e.element.find(".//path") is None


def test_parse_index_rejects_html():
    with pytest.raises(FeedError):
        parse_index(b"<!DOCTYPE html><html><body>404</body></html>")


def test_parse_index_keeps_highest_duplicate():
    data = index_xml(addon_xml("x.y", "1.0.9"), addon_xml("x.y", "1.0.10"), addon_xml("x.y", "1.0.10~beta1"))
    assert parse_index(data)["x.y"].version == "1.0.10"


def test_newest_zip_numeric_and_filters():
    names = ["plugin.video.fen-4.0.9.zip", "plugin.video.fen-4.0.50.zip", "plugin.video.fen-4.0.50 (1).zip",
             "plugin.video.fen-4.0.50.zip.md5", "plugin.video.fenlight-9.9.9.zip", "fen_version"]
    assert newest_zip(names, "plugin.video.fen") == ("plugin.video.fen-4.0.50.zip", "4.0.50")
    assert newest_zip(["readme.md"], "plugin.video.fen") is None


def test_addon_xml_from_zip():
    z = make_zip({"plugin.video.fen/addon.xml": addon_xml("plugin.video.fen", "4.0.50")})
    assert parse_addon_xml(addon_xml_from_zip(z, "plugin.video.fen")).version == "4.0.50"
    with pytest.raises(FeedError):
        addon_xml_from_zip(make_zip({"other/addon.xml": b"<addon/>"}), "plugin.video.fen")


def test_parse_index_corrupt_gzip_is_feed_error():
    bad = gzip.compress(b"<addons>" + b"x" * 500 + b"</addons>")
    bad = bad[:12] + b"\xff" * 20 + bad[32:]
    with pytest.raises(FeedError):
        parse_index(bad)


def test_net_fetch_wraps_http_client_errors():
    import http.client
    from hublib.feeds import Net

    class Boom(Net):
        def _open(self, req):
            raise http.client.IncompleteRead(b"x")

    with pytest.raises(FeedError):
        Boom().fetch("https://example.invalid/a")
    with pytest.raises(FeedError):
        Net().fetch("https://example.invalid/a b")


@pytest.mark.parametrize("version", ["", "1." + "0" * 63, "1.0 beta", "1.0/../x", "1.\u00b2"])
def test_parse_index_rejects_bad_versions(version):
    data = index_xml('<addon id="a.b" version="{}"/>'.format(version).encode("utf-8"))
    with pytest.raises(FeedError):
        parse_index(data)


def test_parse_index_accepts_version_characters():
    v = "1:2.0.3+matrix.1~beta_2-rc" + "0" * 38
    assert len(v) == 64
    assert parse_index(index_xml(addon_xml("a.b", v)))["a.b"].version == v


class _Resp:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _scripted_net(*outcomes):
    """A Net whose _open answers in turn: an int status, or an exception to raise."""
    import urllib.error
    from hublib.feeds import Net

    class Scripted(Net):
        def __init__(self):
            self.calls = []
            self.todo = list(outcomes)

        def _open(self, req):
            self.calls.append((req.get_method(), req.get_header("Range")))
            out = self.todo.pop(0)
            if isinstance(out, BaseException):
                raise out
            if 200 <= out < 300:
                return _Resp(out)
            raise urllib.error.HTTPError(req.full_url, out, "status %d" % out, {}, None)

    return Scripted()


@pytest.mark.parametrize("outcomes, expected", [
    ((200,), "ok"),
    ((404,), "missing"),
    ((410,), "missing"),
    ((503,), "unknown"),
    ((429,), "unknown"),
    ((500,), "unknown"),
    ((__import__("socket").timeout("timed out"),), "unknown"),
    ((__import__("urllib.error").error.URLError(__import__("socket").timeout("t")),), "unknown"),
    ((ConnectionResetError(54, "reset"),), "unknown"),
    ((405, 206), "ok"),
    ((403, 206), "ok"),
    ((405, 404), "missing"),
    ((405, 503), "unknown"),
])
def test_url_status(outcomes, expected):
    net = _scripted_net(*outcomes)
    assert net.url_status("https://dev.example/zips/a/a-1.zip") == expected
    assert net.todo == []
    assert net.calls[0] == ("HEAD", None)
    if len(outcomes) == 2:
        assert net.calls[1] == ("GET", "bytes=0-0")
