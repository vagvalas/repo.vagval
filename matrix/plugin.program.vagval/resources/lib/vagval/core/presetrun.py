"""Applying a preset: what it needs from Kodi (PresetOps) and the small rules around it.

PresetOps is KodiOps plus the four things only a preset does: set a Kodi setting, set an addon's setting, set a skin
setting, and wait. The Kodi side is vagval.kodi.env.KodiPlatformOps; tests use helpers.FakePresetOps. Pure Python,
no Kodi imports.
"""

from abc import abstractmethod
from typing import Any, Union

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


def coerce_setting_value(current: Any, value: str) -> Any:
    """value (text, as a preset holds it) in the kind of `current`, the value Kodi has now.

    A list is comma-separated text ("English,Greek", as guisettings.xml stores it) whose items take the kind of
    the current list's first item (text when it is empty). Raises ValueError for a number that does not parse.
    """
    if isinstance(current, bool):  # before int: bool is an int
        return value.strip().lower() == "true"
    if isinstance(current, int):
        return int(value)
    if isinstance(current, float):
        return float(value)
    if isinstance(current, list):
        if value == "":
            return []
        sample = current[0] if current else ""
        return [coerce_setting_value(sample, item) for item in value.split(",")]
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
