"""The DNS check: which resolvers answer for this connection, and the per-platform help text for changing them.

The probe uses bash.ws (the service the GR wizard uses). It runs only when the user presses DNS check; the wizard
sends it nothing but ten name lookups under a random id and two GETs. It reports the owner of each resolver, so the
verdict ("Your provider's DNS: Cosmote") needs no ASN table. The probe sits behind DnsProbe so another service can
replace it. Pure Python, no Kodi imports.
"""

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Tuple

from vagval.core.download import DownloadError, Opener, fetch_bytes

__all__ = [
    "BASH_WS",
    "LOOKUPS",
    "HELP_PLATFORMS",
    "Resolver",
    "DnsVerdict",
    "DnsProbeError",
    "DnsProbe",
    "BashWsProbe",
    "parse_bash_ws",
    "public_resolver_name",
    "classify",
    "os_release_id",
    "help_platform",
    "DnsHelp",
    "parse_dns_help",
    "help_text",
]

BASH_WS = "https://bash.ws"
LOOKUPS = 10
HELP_PLATFORMS = ("android", "windows", "osx", "ios", "tvos", "linux", "libreelec", "coreelec", "router")

_ID = re.compile(r"[0-9A-Za-z]{1,32}", re.ASCII)  # bash.ws answers a hex id; safe in a URL path and a hostname label
_AS_PREFIX = re.compile(r"^AS[0-9]+\s+")  # "AS6799 Ote SA": the owner is what follows the AS number
_AS_ONLY = re.compile(r"AS[0-9]+")

# (public resolver name, lower-case substrings of the owner name bash.ws reports)
_PUBLIC = (
    ("Cloudflare", ("cloudflare", "as13335")),
    ("Google", ("google", "as15169")),
    ("Quad9", ("quad9", "woodynet", "as19281", "packet clearing house")),
    ("AdGuard", ("adguard",)),
    ("NextDNS", ("nextdns",)),
    ("OpenDNS", ("opendns", "cisco", "as36692")),
    ("CleanBrowsing", ("cleanbrowsing",)),
    ("Control D", ("controld", "control d", "windscribe")),
    ("Mullvad", ("mullvad",)),
    ("DNS.SB", ("dns.sb",)),
)


@dataclass(frozen=True)
class Resolver:
    ip: str
    owner: str
    country: str = ""
    match: str = field(default="", compare=False)  # the whole asn + org text bash.ws gave, for the public-resolver match


@dataclass(frozen=True)
class DnsVerdict:
    status: str  # "ok" | "provider" | "unknown"
    public: Tuple[str, ...]
    providers: Tuple[str, ...]


class DnsProbeError(Exception):
    """The probe could not tell which resolvers answer."""


class DnsProbe(ABC):
    service = ""  # type: str

    @abstractmethod
    def resolvers(self) -> List[Resolver]:
        """The resolvers that answered for this connection. Raises DnsProbeError."""


def _owner(asn: str, org: str) -> str:
    """A resolver's owner as bash.ws names it: asn without its leading AS number ("AS6799 Ote SA" -> "Ote SA"), or org
    when that leaves nothing or only an AS number ("AS13335") and org is not empty."""
    owner = _AS_PREFIX.sub("", asn.strip(), count=1).strip()
    if org and (not owner or _AS_ONLY.fullmatch(owner)):
        return org
    return owner or asn


def parse_bash_ws(data: bytes) -> List[Resolver]:
    try:
        rows = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise DnsProbeError("not JSON: %s" % exc) from exc
    if not isinstance(rows, list):
        raise DnsProbeError("not a list")
    found = []
    for row in rows:
        if isinstance(row, dict) and row.get("type") == "dns":  # a JSON null (None) reads as "", never "None"
            ip, asn, country, org = (str(row.get(key) or "") for key in ("ip", "asn", "country_name", "org"))
            owner = _owner(asn, org)
            found.append(Resolver(ip, owner, country, (asn + " " + org).strip()))
    return found


class BashWsProbe(DnsProbe):
    service = "bash.ws"

    def __init__(self, opener: Opener, lookup: Callable[[str], None], lookups: int = LOOKUPS):
        self._opener = opener
        self._lookup = lookup
        self._lookups = lookups

    def resolvers(self) -> List[Resolver]:
        try:
            test_id = fetch_bytes(BASH_WS + "/id", self._opener, limit=100).decode("ascii").strip()
            if not _ID.fullmatch(test_id):
                raise DnsProbeError("unexpected test id")
            for i in range(1, self._lookups + 1):
                try:
                    self._lookup("%d.%s.bash.ws" % (i, test_id))
                except OSError:
                    pass  # a lookup that fails is fine; the resolver still saw the name
            return parse_bash_ws(fetch_bytes("%s/dnsleak/test/%s?json" % (BASH_WS, test_id), self._opener))
        except (DownloadError, OSError, UnicodeDecodeError) as exc:
            raise DnsProbeError(str(exc)) from exc


def public_resolver_name(owner: str) -> str:
    low = owner.lower()
    for name, needles in _PUBLIC:
        if any(n in low for n in needles):
            return name
    return ""


def classify(resolvers: List[Resolver]) -> DnsVerdict:
    if not resolvers:
        return DnsVerdict("unknown", (), ())
    public = []  # type: List[str]
    providers = []  # type: List[str]
    for resolver in resolvers:
        name = public_resolver_name(resolver.match or resolver.owner)
        target, value = (public, name) if name else (providers, resolver.owner or "?")
        if value not in target:
            target.append(value)
    return DnsVerdict("provider" if providers else "ok", tuple(public), tuple(providers))


def os_release_id(text: str) -> str:
    for line in text.splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key == "ID":
            return value.strip().strip("\"'").lower()
    return ""


def help_platform(platform: str, os_release_text: str) -> str:
    if platform == "linux":
        ident = os_release_id(os_release_text)
        if ident in ("libreelec", "coreelec"):
            return ident
    return platform


@dataclass(frozen=True)
class DnsHelp:
    updated: str
    texts: Dict[str, Dict[str, str]]


def _text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list) and all(isinstance(line, str) for line in value):
        return "\n".join(value)
    raise ValueError("a help text must be a string or a list of strings")


def parse_dns_help(data: bytes) -> DnsHelp:
    """Raises ValueError for anything unusable (load_document then falls back to the cache or the bundled copy)."""
    doc = json.loads(data.decode("utf-8"))
    if not isinstance(doc, dict) or doc.get("schema") != 1:
        raise ValueError("not a schema 1 DNS help document")
    platforms = doc.get("platforms")
    if not isinstance(platforms, dict):
        raise ValueError("platforms is not an object")
    texts = {}  # type: Dict[str, Dict[str, str]]
    for platform, by_lang in platforms.items():
        if not isinstance(by_lang, dict):
            raise ValueError("platform %s is not an object" % platform)
        texts[platform] = {lang: _text(value) for lang, value in by_lang.items()}
    for platform in HELP_PLATFORMS:
        if "en" not in texts.get(platform, {}):
            raise ValueError("platform %s has no English text" % platform)
    return DnsHelp(str(doc.get("updated", "")), texts)


def help_text(help: DnsHelp, platform: str, lang: str) -> str:
    def pick(name: str) -> str:
        by_lang = help.texts.get(name, {})
        return by_lang.get(lang) or by_lang.get("en", "")

    router = pick("router")
    if platform == "router" or platform not in help.texts:
        return router
    return pick(platform) + "\n\n" + router
