"""Applying a preset: what it needs from Kodi (PresetOps) and the small rules around it.

PresetOps is KodiOps plus the four things only a preset does: set a Kodi setting, set an addon's setting, set a skin
setting, and wait. The Kodi side is vagval.kodi.env.KodiPlatformOps; tests use helpers.FakePresetOps. Pure Python,
no Kodi imports.
"""

from abc import abstractmethod
from typing import Any, Optional, Union

from .firstrun import KodiOps

REPOSITORY_ID = "repository.vagval"
REPO_SETTLE_S = 10.0  # how long Kodi gets to read the repository's index after UpdateAddonRepos
PRESET_INSTALL_TIMEOUT_S = 300  # how long one addon of a preset gets to install


class PresetOps(KodiOps):
    """What a preset needs from the running Kodi, on top of KodiOps."""

    @abstractmethod
    def set_kodi_setting(self, setting_id: str, value: str) -> bool:
        """Set a Kodi setting (guisettings id); True when Kodi accepted it. A setting this Kodi does not have is
        refused (False), and the value is converted to the kind the setting has."""

    @abstractmethod
    def set_addon_setting(self, addon_id: str, setting_id: str, value: str) -> bool:
        """Set an addon's setting; True only when Kodi reads the value back unchanged."""

    @abstractmethod
    def set_skin_setting(self, setting_id: str, value: Union[str, bool]) -> None:
        """Set a setting of the skin in use: True sets the switch, False resets it, a string is its text."""

    @abstractmethod
    def wait(self, seconds: float) -> bool:
        """Wait; True when Kodi is shutting down."""


def _item(kind: Optional[str], value: str) -> Any:
    """One list item as Kodi's element type (integer, number, boolean, string) says; ValueError when it does not fit."""
    if kind == "integer":
        return int(value)
    if kind == "number":
        return float(value)
    if kind == "boolean":
        return value.lower() == "true"
    return value


def _kind_of(sample: Any) -> Optional[str]:
    if isinstance(sample, bool):
        return "boolean"
    if isinstance(sample, int):
        return "integer"
    if isinstance(sample, float):
        return "number"
    if isinstance(sample, str):
        return "string"
    return None


def coerce_setting_value(current: Any, value: str, delimiter: str = ",", element_type: Optional[str] = None) -> Any:
    """value (text, as a preset holds it) in the kind of `current`, the value Kodi has now.

    A list is text split on `delimiter` (Kodi's own for that setting; "," as guisettings.xml usually stores it):
    each item is stripped, empty items are dropped, and each becomes `element_type` ("integer", "number", "boolean"
    or "string"). Unknown, the type of the current list's first item is used, and text when that is unknown too.
    Raises ValueError for a number that does not parse.
    """
    if isinstance(current, bool):  # before int: bool is an int
        return value.strip().lower() == "true"
    if isinstance(current, int):
        return int(value)
    if isinstance(current, float):
        return float(value)
    if isinstance(current, list):
        kind = element_type or (_kind_of(current[0]) if current else None)
        return [_item(kind, item.strip()) for item in value.split(delimiter) if item.strip()]
    return value


def ensure_repository(ops: PresetOps) -> bool:
    """Make Kodi see what the VagVal repository offers: False when it is not installed; otherwise enable it if it is
    disabled, have Kodi re-read its repositories and give it a moment."""
    if not ops.has_addon(REPOSITORY_ID):
        return False
    if not ops.is_enabled(REPOSITORY_ID):
        ops.set_enabled(REPOSITORY_ID, True)
    ops.refresh_repos()
    ops.wait(REPO_SETTLE_S)
    return True
