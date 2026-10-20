"""Build catalog (builds.json): parsing, filtering and publishing. Pure Python, no Kodi imports."""

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from vagval import RELEASE_BASE
from vagval.core.versions import in_range, is_newer, parse_version

SCHEMA = 1
_SHA256 = re.compile(r"[0-9a-f]{64}")


class CatalogError(Exception):
    """The catalog as a whole is unusable (not JSON, or an unsupported schema)."""


@dataclass(frozen=True)
class BuildEntry:
    id: str
    builder: str
    name: str
    version: str
    kodi_min: str
    kodi_max: str
    url: str
    size: int
    sha256: str
    skin: str
    description: str = ""
    preview: str = ""
    changelog: str = ""
    min_free_mb: Optional[int] = None


_REQUIRED_STRINGS = ("id", "builder", "name", "version", "url", "skin")
_OPTIONAL_STRINGS = ("description", "preview", "changelog")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _entry_from_dict(raw: Dict[str, Any]) -> BuildEntry:
    """Build a BuildEntry from one catalog dict; raises ValueError naming the problem."""
    for key in _REQUIRED_STRINGS:
        if not _non_empty_str(raw.get(key)):
            raise ValueError("missing or invalid %r" % key)
    kodi = raw.get("kodi")
    if not isinstance(kodi, dict) or not _non_empty_str(kodi.get("min")) or not _non_empty_str(kodi.get("max")):
        raise ValueError("missing or invalid 'kodi.min'/'kodi.max'")
    size = raw.get("size")
    if not _is_int(size) or size <= 0:
        raise ValueError("'size' must be an integer > 0")
    sha256 = raw.get("sha256")
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        raise ValueError("'sha256' must be 64 lowercase hex characters")
    optional = {}  # type: Dict[str, Any]
    for key in _OPTIONAL_STRINGS:
        value = raw.get(key, "")
        if not isinstance(value, str):
            raise ValueError("invalid %r" % key)
        optional[key] = value
    min_free = raw.get("min_free_mb")
    if min_free is not None and (not _is_int(min_free) or min_free <= 0):
        raise ValueError("'min_free_mb' must be an integer > 0")
    return BuildEntry(
        id=raw["id"], builder=raw["builder"], name=raw["name"], version=raw["version"],
        kodi_min=kodi["min"], kodi_max=kodi["max"], url=raw["url"], size=size, sha256=sha256,
        skin=raw["skin"], min_free_mb=min_free, **optional
    )


def parse_catalog(data: bytes) -> Tuple[List[BuildEntry], List[str]]:
    """Parse catalog bytes into (valid entries, error strings for the bad ones).

    Raises CatalogError only when the document is not JSON or its schema is not 1.
    """
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except ValueError as exc:  # includes UnicodeDecodeError and JSONDecodeError
        raise CatalogError("catalog is not valid JSON: %s" % exc)
    schema = doc.get("schema") if isinstance(doc, dict) else None
    if not _is_int(schema) or schema != SCHEMA:
        raise CatalogError("unsupported catalog schema: %r" % (schema,))
    builds = doc.get("builds")
    if not isinstance(builds, list):
        return [], ["'builds' is missing or not a list"]

    entries = []  # type: List[BuildEntry]
    errors = []  # type: List[str]
    seen = set()
    for index, raw in enumerate(builds):
        label = "entry #%d" % index
        if not isinstance(raw, dict):
            errors.append("%s: not an object" % label)
            continue
        if _non_empty_str(raw.get("id")):
            label = raw["id"]
        try:
            entry = _entry_from_dict(raw)
        except ValueError as exc:
            errors.append("%s: %s" % (label, exc))
            continue
        key = (entry.id, entry.version)
        if key in seen:
            errors.append("%s: duplicate id/version %s %s" % (label, entry.id, entry.version))
            continue
        seen.add(key)
        entries.append(entry)
    return entries, errors


def builds_for_kodi(entries: List[BuildEntry], kodi_version: str) -> List[BuildEntry]:
    return [e for e in entries if in_range(kodi_version, e.kodi_min, e.kodi_max)]


def majors_with_builds(entries: List[BuildEntry]) -> List[int]:
    return sorted({parse_version(e.kodi_max)[0] for e in entries})


def find_update(entries: List[BuildEntry], build_id: str, installed_version: str) -> Optional[BuildEntry]:
    """The newest entry for build_id that is newer than installed_version, if any."""
    newer = [e for e in entries if e.id == build_id and is_newer(e.version, installed_version)]
    return max(newer, key=lambda e: parse_version(e.version), default=None)


def release_url(build_id: str, version: str) -> str:
    return "%s/build-%s-%s/%s-%s.zip" % (RELEASE_BASE, build_id, version, build_id, version)


def _entry_to_dict(e: BuildEntry) -> Dict[str, Any]:
    out = {
        "id": e.id, "builder": e.builder, "name": e.name, "version": e.version,
        "kodi": {"min": e.kodi_min, "max": e.kodi_max},
        "url": e.url, "size": e.size, "sha256": e.sha256, "skin": e.skin,
    }  # type: Dict[str, Any]
    for key in _OPTIONAL_STRINGS:
        if getattr(e, key):
            out[key] = getattr(e, key)
    if e.min_free_mb is not None:
        out["min_free_mb"] = e.min_free_mb
    return out


def upsert_entry(catalog: Optional[bytes], entry: BuildEntry) -> bytes:
    """Return catalog bytes with entry added, replacing any entry with the same id and version.

    Raises CatalogError instead of writing when the existing catalog has any invalid content,
    so a publish can never silently drop entries.
    """
    existing = []  # type: List[BuildEntry]
    if catalog is not None:
        existing, errors = parse_catalog(catalog)
        if errors:
            raise CatalogError("existing catalog has invalid content, refusing to overwrite: " + "; ".join(errors))
    kept = [e for e in existing if (e.id, e.version) != (entry.id, entry.version)]
    kept.append(entry)
    kept.sort(key=lambda e: (e.id, parse_version(e.version)))
    doc = {"schema": SCHEMA, "builds": [_entry_to_dict(e) for e in kept]}
    return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
