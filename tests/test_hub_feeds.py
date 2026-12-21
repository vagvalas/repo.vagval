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

    def read(self):
        return b""


def _scripted_net(*outcomes):
    """A Net whose requests (index fetches and zip checks) answer in turn: an int
    status, or an exception to raise. agents records each request's User-Agent."""
    import urllib.error
    from hublib.feeds import Net

    class Scripted(Net):
        def __init__(self):
            self.calls = []
            self.agents = []
            self.todo = list(outcomes)

        def _open(self, req):
            self.calls.append((req.get_method(), req.get_header("Range")))
            self.agents.append(req.get_header("User-agent"))
            out = self.todo.pop(0)
            if isinstance(out, BaseException):
                raise out
            if 200 <= out < 300:
                return _Resp(out)
            raise urllib.error.HTTPError(req.full_url, out, "status %d" % out, {}, None)

        _check = _open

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


def test_requests_send_the_default_user_agent():
    from hublib.feeds import USER_AGENT
    net = _scripted_net(200, 405, 206)
    net.fetch("https://dev.example/addons.xml")
    assert net.url_status("https://dev.example/zips/a/a-1.zip") == "ok"
    assert USER_AGENT == "repo.vagval-hub"
    assert net.agents == [USER_AGENT] * 3


def test_requests_send_a_configured_user_agent():
    net = _scripted_net(200, 405, 206)
    net.fetch("https://dev.example/addons.xml", user_agent=KODI_UA)
    assert net.url_status("https://dev.example/zips/a/a-1.zip", user_agent=KODI_UA) == "ok"
    assert net.agents == [KODI_UA] * 3  # index, HEAD, GET fallback


@pytest.fixture
def server():
    """An HTTP server on 127.0.0.1 only. Set routes[path] = (status, headers, body);
    other paths answer 404. log gets (path, User-Agent) for every request.

    ip is http://127.0.0.1:<port>. named is the same server as http://localhost:<port>,
    a different host name: the cross-host tests start there and redirect to ip, which
    always reaches this server, so a redirect that is wrongly followed shows in log."""
    import http.server
    import threading
    from types import SimpleNamespace

    routes = {}
    log = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def _answer(self, with_body):
            log.append((self.path, self.headers.get("User-Agent")))
            status, headers, body = routes.get(self.path, (404, {}, b""))
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if with_body:
                self.wfile.write(body)

        def do_HEAD(self):
            self._answer(False)

        def do_GET(self):
            self._answer(True)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    port = srv.server_address[1]
    try:
        yield SimpleNamespace(ip="http://127.0.0.1:%d" % port,
                              named="http://localhost:%d" % port,
                              routes=routes, log=log)
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join()


def test_zip_check_follows_a_redirect_on_the_same_host(server):
    from hublib.feeds import Net
    server.routes["/old/a-1.zip"] = (302, {"Location": "/zips/a-1.zip"}, b"")
    server.routes["/zips/a-1.zip"] = (200, {}, b"PK")
    assert Net().url_status(server.ip + "/old/a-1.zip", user_agent=KODI_UA) == "ok"
    assert server.log == [("/old/a-1.zip", KODI_UA), ("/zips/a-1.zip", KODI_UA)]


def test_zip_check_never_follows_a_redirect_to_another_host(server):
    # repo.redwizard.xyz answers a non-Kodi User-Agent with a 302 to google.com.
    from hublib.feeds import Net
    server.routes["/zips/a-1.zip"] = (302, {"Location": server.ip + "/page"}, b"")
    server.routes["/page"] = (200, {}, b"<html></html>")
    assert Net().url_status(server.named + "/zips/a-1.zip") == "unknown"
    assert [path for path, _ in server.log] == ["/zips/a-1.zip"]


def test_zip_check_redirect_to_another_host_is_never_missing(server):
    from hublib.feeds import Net
    server.routes["/zips/a-1.zip"] = (302, {"Location": server.ip + "/gone"}, b"")
    assert Net().url_status(server.named + "/zips/a-1.zip") == "unknown"
    assert [path for path, _ in server.log] == ["/zips/a-1.zip"]


def test_index_fetch_still_follows_a_redirect_to_another_host(server):
    # mirrors.kodi.tv answers the official index with a 302 to a mirror's host.
    from hublib.feeds import Net
    server.routes["/addons.xml.gz"] = (302, {"Location": server.ip + "/m.gz"}, b"")
    server.routes["/m.gz"] = (200, {}, b"<addons/>")
    assert Net().fetch(server.named + "/addons.xml.gz") == b"<addons/>"
    assert [path for path, _ in server.log] == ["/addons.xml.gz", "/m.gz"]


def _redirect(req, newurl, code=302):
    """One hop through the zip checks' redirect handler."""
    from hublib.feeds import _OnHostRedirects
    return _OnHostRedirects().redirect_request(req, None, code, "Found", {}, newurl)


def test_redirect_handler_refuses_a_location_on_another_host():
    import urllib.error
    import urllib.request
    req = urllib.request.Request("https://repo.redwizard.xyz/redwizardrepo/main/a.zip",
                                 method="HEAD")
    with pytest.raises(urllib.error.HTTPError) as exc:
        _redirect(req, "https://www.google.com/")
    assert exc.value.code == 302
    assert "redirect to another host not followed: https://www.google.com/" in str(exc.value)


def test_redirect_handler_checks_every_hop_against_the_first_host():
    import urllib.error
    import urllib.request
    # a4kSubtitles: github.com -> github.com (renamed repo) -> codeload.github.com
    first = urllib.request.Request("https://github.com/newt-sc/a/archive/x.zip", method="HEAD")
    hop1 = _redirect(first, "https://github.com/a4k-openproject/a/archive/x.zip", 301)
    hop2 = _redirect(hop1, "https://codeload.github.com/a4k-openproject/a/zip/x")
    assert hop2.full_url == "https://codeload.github.com/a4k-openproject/a/zip/x"
    assert hop2.origin_req_host == "github.com"
    # Each hop is checked against the first host, not the previous hop: from
    # codeload.github.com, github.com is fine and another github host is not.
    assert _redirect(hop2, "https://github.com/b.zip").full_url == "https://github.com/b.zip"
    with pytest.raises(urllib.error.HTTPError):
        _redirect(hop2, "https://objects.githubusercontent.com/x.zip")
    # Starting on the subdomain, its parent domain is another host.
    with pytest.raises(urllib.error.HTTPError):
        _redirect(urllib.request.Request("https://codeload.github.com/x", method="HEAD"),
                  "https://github.com/x.zip")


@pytest.mark.parametrize("host, url, expected", [
    ("repo.redwizard.xyz", "https://repo.redwizard.xyz/redwizardrepo/main/a.zip", True),
    ("github.com", "https://GitHub.com/a/b/archive/x.zip", True),
    # a4kSubtitles' zips: github.com/.../archive/... -> codeload.github.com
    ("github.com", "https://codeload.github.com/a/b/zip/refs/tags/x", True),
    ("repo.redwizard.xyz", "https://www.google.com/", False),
    ("github.com", "https://evilgithub.com/x.zip", False),
    ("github.com", "https://github.com.evil.example/x", False),
    ("kodifitzwell.github.io", "https://someone.github.io/x.zip", False),
    ("codeload.github.com", "https://github.com/x.zip", False),
    ("github.com", "file:///etc/passwd", False),
])
def test_on_host(host, url, expected):
    from hublib.feeds import on_host
    assert on_host(host, url) is expected
