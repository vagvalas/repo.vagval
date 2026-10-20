"""Build/backup manifest (build.json inside a zip). Pure Python, no Kodi imports."""

import json
from dataclasses import dataclass
from typing import Any, Dict, List

SCHEMA = 1
KINDS = ("build", "backup")


class ManifestError(Exception):
    """The manifest is not valid JSON, has an unsupported schema, or has a missing/invalid field."""


@dataclass
class Manifest:
    kind: str  # "build" or "backup"
    id: str
    version: str
    kodi_min: str
    kodi_max: str
    skin: str
    binary_addons: List[str]
    enable: List[str]
    origins: Dict[str, str]
    settings: Dict[str, str]
    repositories: List[str]
    name: str = ""
    schema: int = SCHEMA


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _non_empty_str(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _required(doc: Dict[str, Any], key: str) -> Any:
    if key not in doc:
        raise ManifestError("missing %r" % key)
    return doc[key]


def _string(doc: Dict[str, Any], key: str) -> str:
    value = _required(doc, key)
    if not isinstance(value, str):
        raise ManifestError("%r must be a string" % key)
    return value


def _non_empty_string(doc: Dict[str, Any], key: str) -> str:
    value = _required(doc, key)
    if not _non_empty_str(value):
        raise ManifestError("%r must be a non-empty string" % key)
    return value


def _string_list(doc: Dict[str, Any], key: str) -> List[str]:
    value = _required(doc, key)
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ManifestError("%r must be a list of strings" % key)
    return list(value)


def _string_map(doc: Dict[str, Any], key: str) -> Dict[str, str]:
    value = _required(doc, key)
    if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
        raise ManifestError("%r must be an object with string values" % key)
    return dict(value)


def load_manifest(data: bytes) -> Manifest:
    """Parse and validate manifest bytes; raises ManifestError naming the problem."""
    try:
        doc = json.loads(data.decode("utf-8-sig"))
    except ValueError as exc:  # includes UnicodeDecodeError and JSONDecodeError
        raise ManifestError("manifest is not valid JSON: %s" % exc)
    if not isinstance(doc, dict):
        raise ManifestError("manifest is not a JSON object")

    schema = _required(doc, "schema")
    if not _is_int(schema) or schema != SCHEMA:
        raise ManifestError("unsupported manifest schema: %r" % (schema,))
    kind = _required(doc, "kind")
    if kind not in KINDS:
        raise ManifestError("'kind' must be one of %s, not %r" % (", ".join(KINDS), kind))
    kodi = _required(doc, "kodi")
    if not isinstance(kodi, dict):
        raise ManifestError("'kodi' must be an object")
    name = doc.get("name", "")
    if not isinstance(name, str):
        raise ManifestError("'name' must be a string")

    return Manifest(
        kind=kind,
        id=_non_empty_string(doc, "id"),
        version=_non_empty_string(doc, "version"),
        kodi_min=_non_empty_string(kodi, "min"),
        kodi_max=_non_empty_string(kodi, "max"),
        skin=_string(doc, "skin"),
        binary_addons=_string_list(doc, "binary_addons"),
        enable=_string_list(doc, "enable"),
        origins=_string_map(doc, "origins"),
        settings=_string_map(doc, "settings"),
        repositories=_string_list(doc, "repositories"),
        name=name,
        schema=schema,
    )


def dump_manifest(m: Manifest) -> bytes:
    doc = {
        "schema": m.schema,
        "kind": m.kind,
        "id": m.id,
        "name": m.name,
        "version": m.version,
        "kodi": {"min": m.kodi_min, "max": m.kodi_max},
        "skin": m.skin,
        "binary_addons": m.binary_addons,
        "enable": m.enable,
        "origins": m.origins,
        "settings": m.settings,
        "repositories": m.repositories,
    }  # type: Dict[str, Any]
    return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
