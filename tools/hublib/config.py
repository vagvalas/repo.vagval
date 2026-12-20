"""Load and validate hub/sources.json; compute hub dirs (source dir x tier)."""
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from .kodiversion import overlap

_NAME_RE = re.compile(r"^[a-z0-9]+$")
_KINDS = ("feed", "folder")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Tier:
    name: str
    minversion: str
    maxversion: Optional[str]
    official: str


@dataclass(frozen=True)
class SourceDir:
    name: str
    info: Optional[str]
    datadir: str
    minversion: Optional[str]
    maxversion: Optional[str]


@dataclass(frozen=True)
class Source:
    name: str
    kind: str
    dirs: Tuple[SourceDir, ...]
    pick: Tuple[str, ...]
    exclude: Tuple[str, ...]
    github: Optional[str]
    folder: Optional[str]
    # Sent instead of the hub's own User-Agent for this source's index fetch and zip
    # checks, for hosts that answer only Kodi (repo.redwizard.xyz redirects the rest).
    user_agent: Optional[str] = None


@dataclass(frozen=True)
class HubDir:
    name: str
    source: str
    sdir: str
    tier: str
    minversion: str
    maxversion: Optional[str]
    datadir: str


@dataclass(frozen=True)
class Config:
    base_url: str
    tiers: Tuple[Tier, ...]
    owners: Dict[str, str]
    overrides: FrozenSet[str]
    sources: Tuple[Source, ...]
    # Ids Kodi bundles itself (system/addon-manifest.xml). A requirement on one is
    # left to Kodi, like xbmc.* / kodi.*: these ids are never resolved or listed,
    # whether or not the official index also has them.
    builtin: FrozenSet[str] = frozenset()
    # Ids the hub never lists, as a pick or a dependency, whoever offers them (repos
    # that carry piracy addons, piracy addons). Picking one is a config error.
    never: FrozenSet[str] = frozenset()


def _name(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _NAME_RE.match(value):
        raise ConfigError("invalid %s name %r (need ^[a-z0-9]+$)" % (what, value))
    return value


def _str_list(value: Any, what: str) -> Tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ConfigError("%s must be a list of strings" % what)
    return tuple(value)


def _req(obj: Any, key: str, what: str) -> Any:
    if not isinstance(obj, dict) or key not in obj:
        raise ConfigError("%s: missing %s" % (what, key))
    return obj[key]


def _parse_dir(raw: Any, kind: str, source: str) -> SourceDir:
    what = "source %s dir" % source
    name = _name(_req(raw, "name", what), "dir")
    info = raw.get("info")
    if kind == "feed" and not info:
        raise ConfigError("%s %s: feed dirs need info" % (what, name))
    return SourceDir(name, info if kind == "feed" else None,
                     _req(raw, "datadir", what),
                     raw.get("minversion"), raw.get("maxversion"))


def _parse_source(raw: Any) -> Source:
    name = _name(_req(raw, "name", "source"), "source")
    kind = _req(raw, "kind", "source %s" % name)
    if kind not in _KINDS:
        raise ConfigError("source %s: unknown kind %r" % (name, kind))
    pick = _str_list(raw.get("pick", []), "source %s pick" % name)
    exclude = _str_list(raw.get("exclude", []), "source %s exclude" % name)
    raw_dirs = _req(raw, "dirs", "source %s" % name)
    if not isinstance(raw_dirs, list) or not raw_dirs:
        raise ConfigError("source %s: dirs must be a non-empty list" % name)
    dirs = tuple(_parse_dir(d, kind, name) for d in raw_dirs)
    if len(set(d.name for d in dirs)) != len(dirs):
        raise ConfigError("source %s: duplicate dir name" % name)
    github = folder = None
    if kind == "folder":
        github = raw.get("github")
        folder = raw.get("folder")
        if not github:
            raise ConfigError("source %s: folder source needs github" % name)
        if not folder:
            raise ConfigError("source %s: folder source needs folder" % name)
        if len(pick) != 1:
            raise ConfigError("source %s: folder source needs exactly one pick" % name)
        if len(dirs) != 1 or dirs[0].name != "main":
            raise ConfigError("source %s: folder source needs a single dir named main" % name)
    user_agent = None  # type: Optional[str]
    if "user_agent" in raw:
        user_agent = raw["user_agent"]
        if (not isinstance(user_agent, str) or not user_agent.strip()
                or not all(" " <= c <= "~" for c in user_agent)):
            raise ConfigError("source %s: user_agent must be a non-empty string of "
                              "printable ASCII" % name)
    return Source(name, kind, dirs, pick, exclude, github, folder, user_agent)


def _parse_tier(raw: Any) -> Tier:
    name = _name(_req(raw, "name", "tier"), "tier")
    return Tier(name, _req(raw, "minversion", "tier %s" % name),
                raw.get("maxversion"), _req(raw, "official", "tier %s" % name))


def load_config(path: str) -> Config:
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    if raw.get("schema") != 1:
        raise ConfigError("unsupported schema %r" % raw.get("schema"))
    base_url = _req(raw, "base_url", "config")
    if not isinstance(base_url, str) or not base_url:
        raise ConfigError("base_url must be a non-empty string")
    if not base_url.endswith("/"):
        base_url += "/"
    tiers = tuple(_parse_tier(t) for t in _req(raw, "tiers", "config"))
    if len(set(t.name for t in tiers)) != len(tiers):
        raise ConfigError("duplicate tier name")
    sources = tuple(_parse_source(s) for s in _req(raw, "sources", "config"))
    seen = set()  # type: set
    for s in sources:
        if s.name in seen:
            raise ConfigError("duplicate source name %r" % s.name)
        seen.add(s.name)
    picked = {}  # type: Dict[str, str]
    for s in sources:
        for addon in s.pick:
            if addon in picked:
                raise ConfigError("%s is picked by both %s and %s"
                                  % (addon, picked[addon], s.name))
            picked[addon] = s.name
    owners = raw.get("owners", {})
    if not isinstance(owners, dict):
        raise ConfigError("owners must be an object")
    for addon, owner in owners.items():
        if owner not in seen:
            raise ConfigError("owners: %s names unknown source %r" % (addon, owner))
        if addon in picked and picked[addon] != owner:
            raise ConfigError("owners: %s names %s, but %s picks it"
                              % (addon, owner, picked[addon]))
    overrides = frozenset(_str_list(raw.get("overrides", []), "overrides"))
    builtin = _str_list(raw.get("builtin", []), "builtin")
    if not all(x.strip() for x in builtin):
        raise ConfigError("builtin ids must be non-empty strings")
    never = _str_list(raw.get("never", []), "never")
    if not all(x.strip() for x in never):
        raise ConfigError("never ids must be non-empty strings")
    for addon in never:
        if addon in picked:
            raise ConfigError("%s is picked by %s but is on the never list"
                              % (addon, picked[addon]))
    return Config(base_url, tiers, dict(owners), overrides, sources, frozenset(builtin),
                  frozenset(never))


def hub_dirs(config: Config) -> List[HubDir]:
    out = []  # type: List[HubDir]
    for s in config.sources:
        for d in s.dirs:
            for t in config.tiers:
                ov = overlap(d.minversion, d.maxversion, t.minversion, t.maxversion)
                if ov is None:
                    continue
                lo, hi = ov
                assert lo is not None  # tiers always have a minversion
                out.append(HubDir("%s-%s-%s" % (s.name, d.name, t.name),
                                  s.name, d.name, t.name, lo, hi, d.datadir))
    return out
