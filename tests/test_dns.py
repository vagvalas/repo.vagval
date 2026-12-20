import json
import os
import socket
from helpers import read

import pytest

from vagval.core.dns import (
    HELP_PLATFORMS,
    BashWsProbe,
    DnsProbeError,
    DnsVerdict,
    Resolver,
    classify,
    help_platform,
    help_text,
    os_release_id,
    parse_bash_ws,
    parse_dns_help,
    public_resolver_name,
)

BASH = json.dumps(
    [
        {"ip": "203.0.113.7", "country": "GR", "country_name": "Greece", "asn": "Cosmote", "type": "ip"},
        {"ip": "162.158.1.1", "country": "DE", "country_name": "Germany", "asn": "Cloudflare, Inc.", "type": "dns"},
        {"ip": "DNS is not leaking.", "country": "", "country_name": "", "asn": "", "type": "conclusion"},
    ]
).encode()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELP = parse_dns_help(read(os.path.join(ROOT, "wizard", "dns-help.json")))
BUNDLED = os.path.join(ROOT, "matrix", "plugin.program.vagval", "resources", "dns-help.json")


class Response:
    status = 200
    headers = {}

    def __init__(self, body):
        self._body = body

    def read(self, n=-1):
        data, self._body = self._body[:n], self._body[n:]
        return data

    def close(self):
        pass


class Serve:
    """An opener serving a url -> bytes map; any other url fails like a dead network."""

    def __init__(self, pages):
        self.pages = pages

    def __call__(self, url, headers):
        if url not in self.pages:
            raise OSError("unreachable: " + url)
        return Response(self.pages[url])


def test_parse_bash_ws_keeps_only_dns_rows():
    assert parse_bash_ws(BASH) == [Resolver("162.158.1.1", "Cloudflare, Inc.", "Germany")]


def test_parse_bash_ws_reads_a_json_null_as_nothing_never_none():  # F3
    rows = b'[{"ip": null, "asn": null, "country_name": null, "type": "dns"}]'
    assert parse_bash_ws(rows) == [Resolver("", "", "")]
    assert classify(parse_bash_ws(rows)).providers == ("?",)  # an owner bash.ws did not name, as for ""


@pytest.mark.parametrize("data", [b"<html>", b'{"a": 1}'])
def test_parse_bash_ws_refuses_what_is_not_a_list(data):
    with pytest.raises(DnsProbeError):
        parse_bash_ws(data)


@pytest.mark.parametrize(
    "owner, name",
    [
        ("Cloudflare, Inc.", "Cloudflare"),
        ("AS13335 Cloudflare", "Cloudflare"),
        ("Google LLC", "Google"),
        ("WoodyNet", "Quad9"),
        ("AdGuard Software Ltd", "AdGuard"),
        ("NextDNS, Inc.", "NextDNS"),
        ("Cisco OpenDNS, LLC", "OpenDNS"),
        ("Cosmote", ""),
        ("Vodafone-panafon Hellenic Telecommunications Company SA", ""),
        ("", ""),
    ],
)
def test_public_resolver_name(owner, name):
    assert public_resolver_name(owner) == name


def test_classify_ok_when_every_resolver_is_public():
    assert classify([Resolver("1", "Cloudflare, Inc.")]) == DnsVerdict("ok", ("Cloudflare",), ())


def test_classify_provider_when_any_resolver_is_not_public():
    assert classify([Resolver("1", "Cloudflare"), Resolver("2", "Cosmote"), Resolver("3", "Cosmote")]) == DnsVerdict(
        "provider", ("Cloudflare",), ("Cosmote",)
    )


def test_classify_names_an_unnamed_owner_with_a_question_mark():
    assert classify([Resolver("1", "")]) == DnsVerdict("provider", (), ("?",))


def test_classify_unknown_without_resolvers():
    assert classify([]).status == "unknown"


def test_probe_asks_for_an_id_looks_up_names_and_reads_the_result():
    looked = []
    pages = {"https://bash.ws/id": b"8412345\n", "https://bash.ws/dnsleak/test/8412345?json": BASH}
    probe = BashWsProbe(Serve(pages), looked.append)
    assert probe.resolvers() == [Resolver("162.158.1.1", "Cloudflare, Inc.", "Germany")]
    assert looked == ["%d.8412345.bash.ws" % i for i in range(1, 11)]


def test_probe_ignores_failed_lookups():
    def lookup(name):
        raise socket.gaierror("no such name")

    pages = {"https://bash.ws/id": b"8412345\n", "https://bash.ws/dnsleak/test/8412345?json": BASH}
    assert BashWsProbe(Serve(pages), lookup).resolvers() == [Resolver("162.158.1.1", "Cloudflare, Inc.", "Germany")]


@pytest.mark.parametrize("body", [b"", b"<html>", b"12 34", b"a" * 33, "caf\u00e9".encode("utf-8"), "\u03b1\u03b2".encode("utf-8")])
def test_probe_refuses_an_id_that_is_not_one(body):
    looked = []
    with pytest.raises(DnsProbeError):
        BashWsProbe(Serve({"https://bash.ws/id": body}), looked.append).resolvers()
    assert looked == []


@pytest.mark.parametrize("test_id", ["8d14529a476d4e17", "ABCdef0123", "8412345", "a" * 32])
def test_probe_accepts_a_numeric_or_hex_id(test_id):
    pages = {"https://bash.ws/id": test_id.encode() + b"\n", "https://bash.ws/dnsleak/test/%s?json" % test_id: BASH}
    looked = []
    assert BashWsProbe(Serve(pages), looked.append).resolvers() == [Resolver("162.158.1.1", "Cloudflare, Inc.", "Germany")]
    assert looked[0] == "1.%s.bash.ws" % test_id


def test_owner_name_drops_the_as_number_prefix():
    rows = b'[{"ip": "1.2.3.4", "asn": "AS6799 Ote SA (Hellenic Telecommunications Organisation)", "country_name": "Greece", "type": "dns"}]'
    assert parse_bash_ws(rows) == [Resolver("1.2.3.4", "Ote SA (Hellenic Telecommunications Organisation)", "Greece")]


def test_owner_name_falls_back_to_org_when_asn_is_empty():
    rows = b'[{"ip": "1.2.3.4", "asn": "", "org": "Some Provider SA", "country_name": "Greece", "type": "dns"}]'
    assert parse_bash_ws(rows)[0].owner == "Some Provider SA"


def test_owner_name_keeps_an_as_number_that_is_not_its_prefix():
    rows = b'[{"ip": "1.2.3.4", "asn": "Acme Transit AS64500 Europe", "org": "", "country_name": "x", "type": "dns"}]'
    assert parse_bash_ws(rows)[0].owner == "Acme Transit AS64500 Europe"


@pytest.mark.parametrize("asn", ["AS13335", "AS13335 ", " AS13335"])
def test_owner_name_is_org_when_asn_is_only_an_as_number(asn):
    rows = json.dumps([{"ip": "1.1.1.1", "asn": asn, "org": "Cloudflare, Inc.", "country_name": "x", "type": "dns"}])
    assert parse_bash_ws(rows.encode())[0].owner == "Cloudflare, Inc."


def test_owner_name_is_the_as_number_when_there_is_nothing_else():
    rows = b'[{"ip": "1.2.3.4", "asn": "AS64500", "org": "", "country_name": "x", "type": "dns"}]'
    assert parse_bash_ws(rows)[0].owner == "AS64500"


def test_public_match_still_sees_the_whole_asn_and_org_text():
    rows = b'[{"ip": "1.1.1.1", "asn": "AS13335", "org": "", "country_name": "x", "type": "dns"}]'
    assert classify(parse_bash_ws(rows)).public == ("Cloudflare",)
    rows = b'[{"ip": "1.1.1.1", "asn": "AS999 Acme", "org": "Google LLC", "country_name": "x", "type": "dns"}]'
    verdict = classify(parse_bash_ws(rows))
    assert verdict.public == ("Google",) and verdict.providers == ()


def test_probe_turns_network_errors_into_probe_errors():
    with pytest.raises(DnsProbeError):
        BashWsProbe(Serve({}), lambda n: None).resolvers()


def test_os_release_id():
    assert os_release_id('NAME="LibreELEC"\nID=libreelec\nVERSION_ID="12.0"') == "libreelec"
    assert os_release_id('ID="coreelec"') == "coreelec" and os_release_id("") == ""


@pytest.mark.parametrize(
    "platform, text, expected",
    [
        ("linux", "ID=libreelec", "libreelec"),
        ("linux", "ID=coreelec", "coreelec"),
        ("linux", "ID=ubuntu", "linux"),
        ("android", "ID=libreelec", "android"),
        ("osx", "", "osx"),
    ],
)
def test_help_platform(platform, text, expected):
    assert help_platform(platform, text) == expected


def test_published_help_has_every_platform_in_english_and_greek():
    for platform in HELP_PLATFORMS:
        for lang in ("en", "el"):
            assert "1.1.1.1" in HELP.texts[platform][lang] or "one.one.one.one" in HELP.texts[platform][lang]


def test_help_text_adds_the_router_note_and_falls_back_to_english():
    assert help_text(HELP, "tvos", "el") == HELP.texts["tvos"]["el"] + "\n\n" + HELP.texts["router"]["el"]
    assert help_text(HELP, "tvos", "de") == help_text(HELP, "tvos", "en")
    assert help_text(HELP, "plan9", "en") == HELP.texts["router"]["en"]


def test_bundled_help_parses():
    assert parse_dns_help(read(BUNDLED)).updated


def test_bundled_help_is_a_byte_identical_copy_of_the_published_one():
    assert read(BUNDLED) == read(os.path.join(ROOT, "wizard", "dns-help.json"))


def test_help_missing_english_is_refused():
    with pytest.raises(ValueError):
        parse_dns_help(b'{"schema": 1, "updated": "x", "platforms": {"router": {"el": "a"}}}')


def _help_json(**changes):
    doc = {"schema": 1, "updated": "x", "platforms": {p: {"en": "t"} for p in HELP_PLATFORMS}}
    doc.update(changes)
    return json.dumps(doc).encode()


@pytest.mark.parametrize(
    "data",
    [
        b"<html>",
        b"[1]",
        _help_json(schema=2),
        _help_json(platforms=[]),
        _help_json(platforms={"router": {"en": "t"}}),
        _help_json(platforms={p: {"en": 5} for p in HELP_PLATFORMS}),
    ],
)
def test_help_that_cannot_be_used_is_refused(data):
    with pytest.raises(ValueError):
        parse_dns_help(data)


def test_help_keeps_extra_platforms_and_joins_lines():
    doc = json.loads(_help_json().decode())
    doc["platforms"]["plan9"] = {"en": ["a", "b"]}
    help = parse_dns_help(json.dumps(doc).encode())
    assert help.texts["plan9"]["en"] == "a\nb"


BANNED_GLYPHS = ("\u2192", "\u24d8", "\u2630")  # arrow, circled i, trigram: Kodi's fonts draw them as boxes
GLYPH_FILES = (
    os.path.join(ROOT, "wizard", "dns-help.json"),
    BUNDLED,
    os.path.join(ROOT, "matrix", "plugin.program.vagval", "resources", "language", "resource.language.en_gb", "strings.po"),
    os.path.join(ROOT, "matrix", "plugin.program.vagval", "resources", "language", "resource.language.el_gr", "strings.po"),
)


@pytest.mark.parametrize("path", GLYPH_FILES)
def test_no_glyphs_kodi_fonts_lack(path):
    text = read(path).decode("utf-8")
    assert [g for g in BANNED_GLYPHS if g in text] == []


def test_dns_help_is_dated_for_the_glyph_fix():
    assert HELP.updated == "2026-12-20"
