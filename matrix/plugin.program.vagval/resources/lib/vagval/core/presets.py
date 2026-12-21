"""The preset catalog: parsing, validation, part keys, selection, install order and checklist rows.

Pure Python, no Kodi imports.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union

from vagval.core.rules import is_excluded_setting
from vagval.core.versions import compare_versions, in_range, kodi_major

SCHEMA = 1
PART_SKIN = "skin"
PART_LANGUAGE = "language"
PART_SUBTITLES = "subtitles"
PART_KODI = "kodi_settings"
ADDON_PREFIX = "addon:"
LAYOUT_PREFIX = "layout:"
CATEGORY_PREFIX = "category:"

_PRESET_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_VERSION = re.compile(r"[0-9]+(\.[0-9]+){0,3}")
_ADDON_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
_SKIN_SETTING_ID = re.compile(r"[A-Za-z0-9_.\-]+")  # ends up inside a Skin.* builtin
_CATEGORY = re.compile(r"[a-z0-9_-]{1,32}")
_SUBTITLE_LANGUAGE = "locale.subtitlelanguage"
_LANGUAGE_KEY = "locale.language"
_LANGUAGE_RESOURCE = "resource.language."
BUNDLED_LANGUAGE = "resource.language.en_gb"  # comes with every Kodi: setting English installs nothing

SettingValue = Union[str, bool]


class PresetError(ValueError):
    """A preset document or one preset is unusable."""


@dataclass(frozen=True)
class PresetAddon:
    id: str
    category: str
    name: str = ""
    replaces: Tuple[str, ...] = ()
    login_hint: str = ""

    @property
    def label(self) -> str:
        return self.name or self.id


@dataclass(frozen=True)
class SkinPart:
    id: str
    settings: Dict[str, SettingValue]


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    description: str
    version: str
    kodi_min: str
    kodi_max: str
    addons: Tuple[PresetAddon, ...]
    skin: Optional[SkinPart]
    language: Dict[str, str]
    subtitles: Dict[str, str]
    kodi_settings: Dict[str, str]
    addon_layouts: Dict[str, Dict[str, str]]


@dataclass(frozen=True)
class ChecklistRow:
    kind: str  # category | addon | skin | language | subtitles | kodi_settings | layout
    key: str
    subject: str


# --- parsing ---------------------------------------------------------------------------------------------------------

def _need(cond: bool, message: str) -> None:
    if not cond:
        raise PresetError(message)


def _string_map(raw: Any, field_name: str) -> Dict[str, str]:
    _need(isinstance(raw, dict), "%s must be an object" % field_name)
    for key, value in raw.items():
        _need(isinstance(value, str), "%s value for %s must be a string" % (field_name, key))
    return dict(raw)


def _no_excluded(settings: Dict[str, Any], field_name: str) -> None:
    for key in settings:
        _need(not is_excluded_setting(key), "%s: %s is a device or remote-access setting" % (field_name, key))


def _addon(raw: Any) -> PresetAddon:
    _need(isinstance(raw, dict), "addon must be an object")
    addon_id = raw.get("id")
    _need(isinstance(addon_id, str) and bool(_ADDON_ID.fullmatch(addon_id)), "addon id %r is not valid" % (addon_id,))
    category = raw.get("category")
    _need(isinstance(category, str) and bool(_CATEGORY.fullmatch(category)),
          "addon %s: category is missing or not valid" % addon_id)
    name = raw.get("name", "")
    hint = raw.get("login_hint", "")
    _need(isinstance(name, str) and isinstance(hint, str), "addon %s: name and login_hint must be strings" % addon_id)
    replaces = raw.get("replaces", [])
    _need(isinstance(replaces, list), "addon %s: replaces must be a list" % addon_id)
    for old in replaces:
        _need(isinstance(old, str) and bool(_ADDON_ID.fullmatch(old)), "addon %s: replaces id %r is not valid" % (addon_id, old))
        _need(old != addon_id, "addon %s: replaces itself" % addon_id)
    return PresetAddon(addon_id, category, name, tuple(replaces), hint)


def _skin(raw: Any) -> Optional[SkinPart]:
    if raw is None:
        return None
    _need(isinstance(raw, dict), "skin must be an object")
    skin_id = raw.get("id")
    _need(isinstance(skin_id, str) and skin_id.startswith("skin.") and bool(_ADDON_ID.fullmatch(skin_id)),
          "skin id %r is not a skin" % (skin_id,))
    settings = raw.get("settings", {})
    _need(isinstance(settings, dict), "skin settings must be an object")
    for key, value in settings.items():
        _need(isinstance(key, str) and bool(_SKIN_SETTING_ID.fullmatch(key)), "skin setting id %r is not valid" % (key,))
        _need(isinstance(value, (str, bool)), "skin setting %s must be a string or true/false" % key)
    return SkinPart(skin_id, dict(settings))


def _language(raw: Any) -> Dict[str, str]:
    language = _string_map(raw, "language")
    if not language:
        return {}
    for key in language:
        _need(key.startswith("locale.") and key != _SUBTITLE_LANGUAGE, "language part: %s does not belong here" % key)
    _need(_LANGUAGE_KEY in language, "language part must include locale.language")
    _need(language[_LANGUAGE_KEY].startswith(_LANGUAGE_RESOURCE),
          "locale.language must start with %s" % _LANGUAGE_RESOURCE)
    _no_excluded(language, "language")
    return language


def _subtitles(raw: Any) -> Dict[str, str]:
    subtitles = _string_map(raw, "subtitles")
    for key in subtitles:
        _need(key.startswith("subtitles.") or key == _SUBTITLE_LANGUAGE, "subtitles part: %s does not belong here" % key)
    _no_excluded(subtitles, "subtitles")
    return subtitles


def _kodi_settings(raw: Any) -> Dict[str, str]:
    settings = _string_map(raw, "kodi_settings")
    for key in settings:
        _need(not key.startswith("locale."), "kodi_settings: %s belongs in the language part" % key)
        _need(not key.startswith("subtitles."), "kodi_settings: %s belongs in the subtitles part" % key)
        _need(key != "lookandfeel.skin", "kodi_settings: lookandfeel.skin belongs in the skin part")
    _no_excluded(settings, "kodi_settings")
    return settings


def _layouts(raw: Any) -> Dict[str, Dict[str, str]]:
    _need(isinstance(raw, dict), "addon_layouts must be an object")
    out = {}  # type: Dict[str, Dict[str, str]]
    for addon_id, settings in raw.items():
        _need(bool(_ADDON_ID.fullmatch(addon_id)), "addon_layouts: addon id %r is not valid" % addon_id)
        out[addon_id] = _string_map(settings, "addon_layouts %s" % addon_id)
    return out


def preset_from_dict(raw: Any) -> Preset:
    _need(isinstance(raw, dict), "preset must be an object")
    preset_id = raw.get("id")
    _need(isinstance(preset_id, str) and bool(_PRESET_ID.fullmatch(preset_id)), "id %r is not valid" % (preset_id,))
    name = raw.get("name")
    _need(isinstance(name, str) and bool(name.strip()), "name is missing")
    description = raw.get("description", "")
    _need(isinstance(description, str), "description must be a string")
    version = raw.get("version")
    _need(isinstance(version, str) and bool(_VERSION.fullmatch(version)), "version %r is not valid" % (version,))
    kodi = raw.get("kodi")
    _need(isinstance(kodi, dict) and all(isinstance(kodi.get(k), str) and kodi.get(k) for k in ("min", "max")),
          "kodi must be {min, max}")
    addons_raw = raw.get("addons", [])
    _need(isinstance(addons_raw, list), "addons must be a list")
    addons = [_addon(a) for a in addons_raw]
    seen = set()  # type: Set[str]
    for addon in addons:
        _need(addon.id.lower() not in seen, "duplicate addon %s" % addon.id)
        seen.add(addon.id.lower())
    return Preset(
        id=preset_id, name=name, description=description, version=version,
        kodi_min=kodi["min"], kodi_max=kodi["max"], addons=tuple(addons),
        skin=_skin(raw.get("skin")), language=_language(raw.get("language", {})),
        subtitles=_subtitles(raw.get("subtitles", {})), kodi_settings=_kodi_settings(raw.get("kodi_settings", {})),
        addon_layouts=_layouts(raw.get("addon_layouts", {})),
    )


def preset_to_dict(preset: Preset) -> Dict[str, Any]:
    addons = []
    for a in preset.addons:
        item = {"id": a.id, "category": a.category}  # type: Dict[str, Any]
        if a.name:
            item["name"] = a.name
        if a.replaces:
            item["replaces"] = list(a.replaces)
        if a.login_hint:
            item["login_hint"] = a.login_hint
        addons.append(item)
    return {
        "id": preset.id, "name": preset.name, "description": preset.description, "version": preset.version,
        "kodi": {"min": preset.kodi_min, "max": preset.kodi_max},
        "addons": addons,
        "skin": None if preset.skin is None else {"id": preset.skin.id, "settings": dict(preset.skin.settings)},
        "language": dict(preset.language), "subtitles": dict(preset.subtitles),
        "kodi_settings": dict(preset.kodi_settings),
        "addon_layouts": {k: dict(v) for k, v in preset.addon_layouts.items()},
    }


def parse_presets(data: bytes) -> Tuple[List[Preset], List[str]]:
    """(presets, problems); a bad preset is left out with a problem. An unusable document raises PresetError."""
    try:
        document = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise PresetError("presets file is not JSON: %s" % exc)
    _need(isinstance(document, dict) and document.get("schema") == SCHEMA, "presets file has an unsupported schema")
    items = document.get("presets")
    _need(isinstance(items, list), "presets file has no presets list")
    presets = []  # type: List[Preset]
    problems = []  # type: List[str]
    seen = set()  # type: Set[str]
    for n, raw in enumerate(items, 1):
        label = raw.get("id", "?") if isinstance(raw, dict) else "?"
        try:
            preset = preset_from_dict(raw)
        except PresetError as exc:
            problems.append("preset %d (%s): %s" % (n, label, exc))
            continue
        if preset.id in seen:
            problems.append("preset %d (%s): duplicate preset id" % (n, preset.id))
            continue
        seen.add(preset.id)
        presets.append(preset)
    return presets, problems


def dump_presets(presets: List[Preset]) -> bytes:
    text = json.dumps({"schema": SCHEMA, "presets": [preset_to_dict(p) for p in presets]}, indent=2, ensure_ascii=False)
    return (text + "\n").encode("utf-8")


# --- lookup ----------------------------------------------------------------------------------------------------------

def presets_for_kodi(presets: List[Preset], kodi_version: str) -> List[Preset]:
    return [p for p in presets if in_range(kodi_version, p.kodi_min, p.kodi_max)]


def majors_with_presets(presets: List[Preset]) -> List[int]:
    return sorted({kodi_major(p.kodi_min) for p in presets})


def find_preset(presets: List[Preset], preset_id: str) -> Optional[Preset]:
    return next((p for p in presets if p.id == preset_id), None)


def find_update(presets: List[Preset], preset_id: str, installed_version: str) -> Optional[Preset]:
    preset = find_preset(presets, preset_id)
    if preset is not None and compare_versions(preset.version, installed_version) > 0:
        return preset
    return None


# --- parts -----------------------------------------------------------------------------------------------------------

def category_order(preset: Preset) -> List[str]:
    return list(dict.fromkeys(a.category for a in preset.addons))


def _addons_grouped(preset: Preset) -> List[PresetAddon]:
    return [a for c in category_order(preset) for a in preset.addons if a.category == c]


def part_keys(preset: Preset) -> List[str]:
    keys = [ADDON_PREFIX + a.id for a in _addons_grouped(preset)]
    if preset.skin is not None:
        keys.append(PART_SKIN)
    if preset.language:
        keys.append(PART_LANGUAGE)
    if preset.subtitles:
        keys.append(PART_SUBTITLES)
    if preset.kodi_settings:
        keys.append(PART_KODI)
    keys.extend(LAYOUT_PREFIX + a for a in preset.addon_layouts)
    return keys


def select_parts(preset: Preset, ticked: Iterable[str]) -> Preset:
    on = set(ticked)
    return Preset(
        id=preset.id, name=preset.name, description=preset.description, version=preset.version,
        kodi_min=preset.kodi_min, kodi_max=preset.kodi_max,
        addons=tuple(a for a in preset.addons if ADDON_PREFIX + a.id in on),
        skin=preset.skin if PART_SKIN in on else None,
        language=preset.language if PART_LANGUAGE in on else {},
        subtitles=preset.subtitles if PART_SUBTITLES in on else {},
        kodi_settings=preset.kodi_settings if PART_KODI in on else {},
        addon_layouts={k: v for k, v in preset.addon_layouts.items() if LAYOUT_PREFIX + k in on},
    )


def language_resource(preset: Preset) -> str:
    return preset.language.get(_LANGUAGE_KEY, "")


def install_order(preset: Preset) -> List[str]:
    order = []  # type: List[str]
    if language_resource(preset):
        order.append(language_resource(preset))
    if preset.skin is not None:
        order.append(preset.skin.id)
    order.extend(a.id for a in _addons_grouped(preset))
    return order


def installs(preset: Preset) -> List[str]:
    """install_order without BUNDLED_LANGUAGE (any case): the ids that have to come from a repository."""
    return [addon_id for addon_id in install_order(preset) if addon_id.lower() != BUNDLED_LANGUAGE]


def checklist_rows(preset: Preset) -> List[ChecklistRow]:
    rows = []  # type: List[ChecklistRow]
    for category in category_order(preset):
        rows.append(ChecklistRow("category", CATEGORY_PREFIX + category, category))
        rows.extend(ChecklistRow("addon", ADDON_PREFIX + a.id, a.label)
                    for a in preset.addons if a.category == category)
    if preset.skin is not None:
        rows.append(ChecklistRow(PART_SKIN, PART_SKIN, preset.skin.id))
    if preset.language:
        rows.append(ChecklistRow(PART_LANGUAGE, PART_LANGUAGE, preset.language.get(_LANGUAGE_KEY, "")))
    if preset.subtitles:
        rows.append(ChecklistRow(PART_SUBTITLES, PART_SUBTITLES, str(len(preset.subtitles))))
    if preset.kodi_settings:
        rows.append(ChecklistRow(PART_KODI, PART_KODI, str(len(preset.kodi_settings))))
    labels = {a.id: a.label for a in preset.addons}
    rows.extend(ChecklistRow("layout", LAYOUT_PREFIX + a, labels.get(a, a)) for a in preset.addon_layouts)
    return rows


def ticked_from_rows(rows: List[ChecklistRow], selected: Iterable[int]) -> Set[str]:
    """Part keys ticked in the checklist; an unticked category row drops its addon rows (and only those)."""
    chosen = set(selected)
    ticked = set()  # type: Set[str]
    group_on = True
    for index, row in enumerate(rows):
        if row.kind == "category":
            group_on = index in chosen
        elif index in chosen and (row.kind != "addon" or group_on):
            ticked.add(row.key)
    return ticked
