"""Applying a preset: what it needs from Kodi (PresetOps), and Phase B (run_preset_setup, spec §6.4).

PresetOps is KodiOps plus the things only a preset does: set a Kodi setting, set an addon's setting, set a skin
setting, wait, and say which addons Kodi's repositories have. The Kodi side is vagval.kodi.env.KodiPlatformOps; tests
use helpers.FakePresetOps.

Phase B runs from the preset marker (preset_pending.json), which carries the preset cut down to its ticked parts, so
it needs no catalog. Its steps, in order (each runs only when the preset has something for it):
1. "repository": repository.vagval enabled and re-read (ensure_repository), when anything is to be installed (the
   English that comes with Kodi, presets.BUNDLED_LANGUAGE, is not).
2. "replace:<old>": an addon a ticked one replaces is disabled and its addons/ folder removed (its addon_data stays).
3. "install:<id>": the language resource, the skin, then the addons (presets.install_order), through Kodi. Kodi is
   asked once per run which addons its repositories have (PresetOps.installable_ids): one they do not have fails at
   once instead of waiting PRESET_INSTALL_TIMEOUT_S, and is retried like one that timed out.
4. "settings:language", "settings:subtitles", "settings:kodi": the Kodi settings of those parts, by JSON-RPC.
5. "skin": switch to the skin, then its skin settings.
6. "settings:look": the lookandfeel.* Kodi settings, after the switch, since Kodi checks them against the skin.
7. "layout:<addon>": the addon's settings, never one that is or looks like a login (keepmap.without_logins).
8. "logins" (smart reset only): the logins Phase A saved, put back through Kodi (an addon of the preset that did not
   install keeps them waiting for a retry).
Each finished step is added to the marker's done list, with the failures it had, before the next one starts: a Kodi
killed mid-way resumes at the next start with the first step not done. The attempt is counted before any work (never
while Kodi is shutting down: then nothing starts) and the setup given up after firstrun.MAX_ATTEMPTS. A step never
stops the run for something that failed: that is recorded (SetupResult.failures) and the setup goes on. Kodi shutting
down stops it before the next step, and an install or skin switch that fails because of it is no failure: that step
runs again at the next start.

Files go through the FS passed in, Kodi through PresetOps. Pure Python, no Kodi imports.
"""

import dataclasses
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple, Union

from .firstrun import MAX_ATTEMPTS, KodiOps
from .fs import FS
from .installer import hand_preset_logins_to_retry
from .keepmap import KeepMap, SavedLogins, merge_settings_xml, restore_logins, without_logins
from .presets import (
    ADDON_PREFIX,
    LAYOUT_PREFIX,
    PART_KODI,
    PART_LANGUAGE,
    PART_SKIN,
    PART_SUBTITLES,
    Preset,
    PresetError,
    SkinPart,
    install_order,
    installs,
    language_resource,
    part_keys,
    preset_from_dict,
)
from .record import (
    PRESET_LOGINS,
    InstallRecord,
    PresetMarker,
    WizardPaths,
    clear_preset_marker,
    read_json,
    read_preset_marker,
    read_record,
    write_json,
    write_preset_marker,
    write_record,
)
from .rules import PROTECTED_ADDONS
from .rules import addon_id as addon_xml_id

REPOSITORY_ID = "repository.vagval"
REPO_SETTLE_S = 10.0  # how long Kodi gets to read the repository's index after UpdateAddonRepos
PRESET_INSTALL_TIMEOUT_S = 300  # how long one addon of a preset gets to install
REQUERY_WAIT_S = 60  # once per run: how long Kodi gets to learn an addon missing from its installable list
REQUERY_POLL_S = 5  # that wait is made of waits this long, each ends at once when Kodi shuts down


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

    def installable_ids(self) -> Optional[Iterable[str]]:
        """The ids of the addons Kodi can install from its repositories now (installed ones may be among them); None
        when Kodi does not say. Compared ignoring case; an empty answer says nothing either. This default never
        says."""
        return None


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


# ---- Phase B ---------------------------------------------------------------------------------------

GAVE_UP = "gave_up"  # the one failure of a setup that was given up
_LOOK_PREFIX = "lookandfeel."
_PROTECTED = frozenset(addon.lower() for addon in PROTECTED_ADDONS)  # a preset never replaces these
_LANGUAGE_KEY = "locale.language"
# The order of the part kinds in presets.part_keys: what a merged record's parts are sorted by.
_PART_RANK = {PART_SKIN: 1, PART_LANGUAGE: 2, PART_SUBTITLES: 3, PART_KODI: 4}


class SetupUI(ABC):
    """What Phase B shows while it runs (on a device, a progress dialog, in the foreground or the background)."""

    @abstractmethod
    def step(self, code: str, subject: str, done: int, total: int) -> None:
        """A step starts. code and subject: "repository" and the repository's id, "replace" and the old addon's id,
        "install" and the addon's name, "settings" and the part's key, "skin" and the skin's id, "layout" and the
        addon's name, "logins" and "". done of this run's total steps are finished. Never raises."""


@dataclass
class SetupResult:
    status: str  # "ready", "partial", "gave_up" or "aborted" (Kodi is shutting down: the marker stays, no record)
    name: str
    version: str
    installed: List[str]  # the ids of install_order whose install step finished without a failure, in that order
    failures: List[str]  # what did not work, in the order it happened (see run_preset_setup)
    login_hints: List[Tuple[str, str]]  # (addon name, its login_hint) for each installed addon that has one
    retry: List[str]  # this run's part keys a retry would run again (retry_parts); see _write_record
    labels: Dict[str, str]  # addon id -> the preset's name for it (the id when it has none), for messages
    notes: List[str] = field(default_factory=list)  # things done another way, for the log only


Step = Tuple[str, str, str, Callable[[List[str]], bool]]  # (key, code, subject, run(failures) -> False: aborted)


def retry_parts(failures: List[str], preset: Preset) -> List[str]:
    """The part keys of preset a retry has to run again for these failures, in part_keys order, each once.

    install:<language resource> -> language; install:<skin> and skin:<skin> -> skin; another install:<id> ->
    addon:<id>; setting:<part>:<id> -> <part>; layout-missing:<id> -> layout:<id>; replace:<old> -> the addon whose
    replaces lists old. "repository" and "gave_up" need nothing of their own.
    """
    skin = preset.skin.id if preset.skin is not None else None
    replacing = {}  # type: Dict[str, str]
    for addon in preset.addons:
        for old in addon.replaces:
            replacing.setdefault(old, addon.id)
    wanted = set()  # type: Set[str]
    for failure in failures:
        kind, _, subject = failure.partition(":")
        if kind == "install":
            if subject == language_resource(preset):
                wanted.add(PART_LANGUAGE)
            elif subject == skin:
                wanted.add(PART_SKIN)
            else:
                wanted.add(ADDON_PREFIX + subject)
        elif kind == "setting":
            wanted.add(subject.partition(":")[0])
        elif kind == "skin":
            wanted.add(PART_SKIN)
        elif kind == "layout-missing":
            wanted.add(LAYOUT_PREFIX + subject)
        elif kind == "replace" and subject in replacing:
            wanted.add(ADDON_PREFIX + replacing[subject])
    return [key for key in part_keys(preset) if key in wanted]


def restore_logins_live(ops: PresetOps, fs: FS, home: str, saved: SavedLogins, km: KeepMap) -> SavedLogins:
    """Put saved logins back while Kodi runs; returns what still waits (a db store whose database or row is not
    there yet).

    Only the addons the keepmap lists and Kodi has installed: an xml store through Kodi's own settings layer
    (ops.set_addon_setting, so Kodi does not overwrite them with what it holds), each setting Kodi does not take
    written into settings.xml instead (keepmap.restore_logins); db and file stores by keepmap.restore_logins. The
    logins of an addon that is not installed are dropped: the automatic backup has them.
    """
    waiting = {}  # type: SavedLogins
    for addon_id, values in saved.items():
        entry = km.get(addon_id)
        if entry is None or not isinstance(values, dict) or not ops.has_addon(addon_id):
            continue
        if entry.store == "xml":
            listed = {k: v for k, v in values.items() if k in entry.settings and isinstance(v, str)}
            values = {k: v for k, v in listed.items() if not ops.set_addon_setting(addon_id, k, v)}
        if values:
            waiting.update(restore_logins(fs, home, {addon_id: values}, km))
    return waiting


def _labels(preset: Preset) -> Dict[str, str]:
    """SetupResult.labels: every id of install_order, by the preset's name for it when it has one."""
    labels = {addon_id: addon_id for addon_id in install_order(preset)}
    labels.update((addon.id, addon.label) for addon in preset.addons)
    return labels


def _installed(preset: Preset, marker: PresetMarker) -> List[str]:
    """The ids of install_order whose install step finished without a failure."""
    return [
        addon_id for addon_id in install_order(preset)
        if "install:" + addon_id in marker.done and "install:" + addon_id not in marker.failed
    ]  # fmt: skip


def _addon_id_in(fs: FS, folder: str) -> Optional[str]:
    """The id addon.xml in folder gives; None when there is none or it cannot be read."""
    path = os.path.join(folder, "addon.xml")
    if not fs.exists(path):
        return None
    try:
        return addon_xml_id(fs.read_bytes(path))
    except (OSError, ValueError, LookupError):  # unreadable, unparseable, no id, or an unknown encoding
        return None


def _replaced_ids(preset: Preset) -> List[str]:
    """The old ids the preset's addons replace, in preset order, each once, never a protected one (the replace steps
    there are)."""
    olds = [old for addon in preset.addons for old in addon.replaces if old.lower() not in _PROTECTED]
    return list(dict.fromkeys(olds))


def replace_matches(fs: FS, home: str, old: str, ours: Set[str]) -> List[Tuple[str, str]]:
    """(folder, addon id as addon.xml spells it) of each addons/ folder a replace of old removes: its addon.xml id is
    old ignoring case, but never exactly one of ours (the preset's own addon ids: plugin.video.alivegr replacing
    plugin.video.AliveGR), nor the wizard, its repository or certifi (rules.PROTECTED_ADDONS, by folder name or id)."""
    addons = os.path.join(home, "addons")
    found = []  # type: List[Tuple[str, str]]
    for folder in fs.listdir(addons)[0]:
        if folder.lower() in _PROTECTED:
            continue
        path = os.path.join(addons, folder)
        ident = _addon_id_in(fs, path)
        if ident is None or ident.lower() != old.lower() or ident in ours or ident.lower() in _PROTECTED:
            continue
        found.append((path, ident))
    return found


def replaced_addons(fs: FS, home: str, preset: Preset) -> List[str]:
    """The installed addons (ids as their addon.xml spells them) Phase B's replace steps would remove for preset, cut
    down to its ticked parts (presets.select_parts), each once: what the On top question names."""
    ours = {addon.id for addon in preset.addons}
    names = [ident for old in _replaced_ids(preset) for _, ident in replace_matches(fs, home, old, ours)]
    return list(dict.fromkeys(names))


def _ensure_enabled(ops: PresetOps, addon_id: str) -> None:
    if not ops.is_enabled(addon_id):
        ops.set_enabled(addon_id, True)


def _merged_parts(older: List[str], newer: List[str]) -> List[str]:
    """Both lists of part keys, each once, the kinds in part_keys order (addons, skin, language, subtitles, Kodi
    settings, layouts); within a kind, the older ones first."""
    merged = list(dict.fromkeys(older + newer))

    def rank(key: str) -> int:
        if key.startswith(ADDON_PREFIX):
            return 0
        return _PART_RANK.get(key, 5)

    return sorted(merged, key=rank)


class _PhaseB:
    """One run of Phase B for a marker whose preset parsed."""

    def __init__(self, fs: FS, paths: WizardPaths, ops: PresetOps, km: KeepMap, marker: PresetMarker, preset: Preset):
        self.fs, self.paths, self.ops, self.km = fs, paths, ops, km
        self.marker = marker
        self.preset = preset
        self.labels = _labels(preset)
        self.notes = []  # type: List[str]
        self._installable = None  # type: Optional[Set[str]]  # PresetOps.installable_ids, lower case; None: unknown
        self._asked = False
        self._requeried = False

    # ---- the steps ----

    def steps(self) -> List[Step]:
        """Every step of the preset, in order, each key once."""
        preset = self.preset
        steps = []  # type: List[Step]
        order = install_order(preset)
        if installs(preset):
            steps.append(("repository", "repository", REPOSITORY_ID, self._repository))
        for old in _replaced_ids(preset):
            steps.append(("replace:" + old, "replace", old, self._replacer(old)))
        for addon_id in order:
            steps.append(("install:" + addon_id, "install", self.labels[addon_id], self._installer(addon_id)))
        language = sorted(preset.language.items(), key=lambda item: item[0] != _LANGUAGE_KEY)
        settings = [item for item in preset.kodi_settings.items() if not item[0].startswith(_LOOK_PREFIX)]
        look = [item for item in preset.kodi_settings.items() if item[0].startswith(_LOOK_PREFIX)]
        for key, part, items in (
            ("settings:language", PART_LANGUAGE, language),
            ("settings:subtitles", PART_SUBTITLES, list(preset.subtitles.items())),
            ("settings:kodi", PART_KODI, settings),
        ):
            if items:
                steps.append((key, "settings", part, self._setter(part, items)))
        if preset.skin is not None:
            steps.append(("skin", "skin", preset.skin.id, self._switcher(preset.skin)))
        if look:
            steps.append(("settings:look", "settings", PART_KODI, self._setter(PART_KODI, look)))
        for addon_id in preset.addon_layouts:
            label = self.labels.get(addon_id, addon_id)  # an unticked addon is not in the cut-down preset
            steps.append(("layout:" + addon_id, "layout", label, self._layouter(addon_id)))
        if self.marker.mode == "smart":
            steps.append(("logins", "logins", "", self._logins))
        seen = set()  # type: Set[str]
        unique = []  # type: List[Step]
        for step in steps:  # two addons replacing the same old one: one step
            if step[0] not in seen:
                seen.add(step[0])
                unique.append(step)
        return unique

    def _repository(self, failures: List[str]) -> bool:
        if not ensure_repository(self.ops):
            failures.append("repository")
        return True

    def _replacer(self, old: str) -> Callable[[List[str]], bool]:
        def run(failures: List[str]) -> bool:
            """Disable and remove every addons/ folder replace_matches finds for old."""
            matches = replace_matches(self.fs, self.paths.home, old, {addon.id for addon in self.preset.addons})
            for path, ident in matches:
                self.ops.set_enabled(ident, False)
                if self.fs.rmtree(path) and not failures:  # files stayed
                    failures.append("replace:" + old)
            if matches:
                self.ops.refresh_repos()
            return True

        return run

    def _snapshot(self) -> None:
        ids = self.ops.installable_ids()
        self._installable = {i.lower() for i in ids} if ids else None
        self.notes.append("installable ids Kodi reported: %d" % (len(self._installable) if self._installable else 0))

    def _offered(self, addon_id: str) -> bool:
        """False when Kodi's repositories do not have addon_id; True when they do, or when Kodi does not say. Kodi is
        asked the first time this run needs it (PresetOps.installable_ids). The first time an id is missing from that
        answer, the run waits once (REQUERY_WAIT_S, ended at once by shutdown) and asks again, keeping the new answer;
        only an id still missing fails. Shutdown during the wait: False, and the caller sees ops.aborting()."""
        if not self._asked:
            self._asked = True
            self._snapshot()
        if self._installable is None or addon_id.lower() in self._installable:
            return True
        if self._requeried:
            return False
        self._requeried = True
        for _ in range(int(REQUERY_WAIT_S // REQUERY_POLL_S)):
            if self.ops.wait(REQUERY_POLL_S):
                return False
        self._snapshot()
        return self._installable is None or addon_id.lower() in self._installable

    def _installer(self, addon_id: str) -> Callable[[List[str]], bool]:
        def run(failures: List[str]) -> bool:
            if self.ops.has_addon(addon_id):
                _ensure_enabled(self.ops, addon_id)
            elif not self._offered(addon_id):  # no wait for what can never come: the same failure as a timeout
                if self.ops.aborting():
                    return False
                failures.append("install:" + addon_id)
                self.notes.append("install:%s: not available in Kodi's repositories" % addon_id)
            elif self.ops.install_addon(addon_id, PRESET_INSTALL_TIMEOUT_S):
                _ensure_enabled(self.ops, addon_id)
            elif self.ops.aborting():
                return False
            else:
                failures.append("install:" + addon_id)
            return True

        return run

    def _setter(self, part: str, items: List[Tuple[str, str]]) -> Callable[[List[str]], bool]:
        def run(failures: List[str]) -> bool:
            for setting_id, value in items:
                if not self.ops.set_kodi_setting(setting_id, value):
                    failures.append("setting:%s:%s" % (part, setting_id))
            return True

        return run

    def _switcher(self, skin: SkinPart) -> Callable[[List[str]], bool]:
        def run(failures: List[str]) -> bool:
            """Switch to the skin, then its skin settings; a switch that did not hold gets no skin settings."""
            if not self.ops.set_skin(skin.id):
                if self.ops.aborting():
                    return False
                failures.append("skin:" + skin.id)
                return True
            for setting_id, value in skin.settings.items():
                self.ops.set_skin_setting(setting_id, value)
            return True

        return run

    def _layouter(self, addon_id: str) -> Callable[[List[str]], bool]:
        def run(failures: List[str]) -> bool:
            """The layout's settings through Kodi; the ones Kodi does not keep go into the addon's settings.xml."""
            if not self.ops.has_addon(addon_id):
                failures.append("layout-missing:" + addon_id)
                return True
            values = without_logins(addon_id, self.preset.addon_layouts[addon_id], self.km)
            unkept = {}  # type: Dict[str, str]
            for setting_id, value in values.items():
                if not self.ops.set_addon_setting(addon_id, setting_id, str(value)):
                    unkept[setting_id] = str(value)
            if unkept:
                path = os.path.join(self.paths.home, "userdata", "addon_data", addon_id, "settings.xml")
                existing = self.fs.read_bytes(path) if self.fs.exists(path) else None
                self.fs.write_bytes(path, merge_settings_xml(existing, unkept))
                self.notes.extend("layout-file:%s:%s" % (addon_id, setting_id) for setting_id in unkept)
            return True

        return run

    def _logins(self, failures: List[str]) -> bool:
        """The logins Phase A saved (keep/PRESET_LOGINS; missing or damaged: none) go back through Kodi. Those of an
        addon of the preset that is still not installed (its install failed) and what still waits go to the login
        retry (keep/pending_logins.json), so a later retry of the addon finds them; the logins of an addon that is
        neither installed nor in the preset are dropped (the automatic backup has them). The saved file is removed."""
        fs, paths = self.fs, self.paths
        path = os.path.join(paths.keep, PRESET_LOGINS)
        saved = read_json(fs, path) or {}
        ours = set(install_order(self.preset))
        missing = {k: v for k, v in saved.items() if k in ours and not self.ops.has_addon(k)}
        rest = {k: v for k, v in saved.items() if k not in missing}
        waiting = restore_logins_live(self.ops, fs, paths.home, rest, self.km) if rest else {}
        waiting.update(missing)
        if waiting:
            write_json(fs, path, waiting)
            hand_preset_logins_to_retry(fs, paths)
        elif not fs.delete(path):
            raise OSError("cannot remove %s" % path)
        return True

    # ---- the run ----

    def run(self, ui: SetupUI) -> Optional[SetupResult]:
        """The steps not done yet; None once they all ran, an "aborted" result when Kodi is shutting down."""
        todo = [step for step in self.steps() if step[0] not in self.marker.done]
        for n, (key, code, subject, step) in enumerate(todo):
            if self.ops.aborting():
                return self.result("aborted")
            ui.step(code, subject, n, len(todo))
            failures = []  # type: List[str]
            if not step(failures):
                return self.result("aborted")
            self.marker = dataclasses.replace(
                self.marker, done=self.marker.done + [key], failed=self.marker.failed + failures
            )
            write_preset_marker(self.fs, self.paths, self.marker)
        return None

    def result(self, status: str) -> SetupResult:
        installed = _installed(self.preset, self.marker)
        failures = list(self.marker.failed)
        hints = [] if status == "aborted" else [
            (addon.label, addon.login_hint) for addon in self.preset.addons
            if addon.login_hint and addon.id in installed
        ]  # fmt: skip
        retry = [] if status == "aborted" else retry_parts(failures, self.preset)
        return SetupResult(
            status, self.marker.name, self.marker.version, installed, failures, hints, retry, self.labels,
            list(self.notes),
        )  # fmt: skip


def _write_record(fs: FS, paths: WizardPaths, preset: Preset, marker: PresetMarker, installed: List[str],
                  failed_parts: List[str], now: Callable[[], str]) -> None:  # fmt: skip
    """The install record of this setup, merged with the existing one when that is of the same preset: its parts and
    addons stay, the newer ones added, and its failed parts stay unless this setup ran them again (failed_parts is
    then the older failed parts not in marker.parts plus failed_parts, in part order)."""
    record = InstallRecord(
        build_id=preset.id, name=preset.name, version=preset.version, kodi_min=preset.kodi_min,
        kodi_max=preset.kodi_max, addons=list(installed), installed_at=now(), complete=True,
        parts=list(marker.parts), failed_parts=list(failed_parts),
    )  # fmt: skip
    older = read_record(fs, paths)
    if older is not None and older.build_id == record.build_id:
        record.parts = _merged_parts(older.parts, record.parts)
        record.addons = list(dict.fromkeys(older.addons + record.addons))
        still_failed = [key for key in older.failed_parts if key not in marker.parts]
        record.failed_parts = _merged_parts(still_failed, record.failed_parts)
    write_record(fs, paths, record)


def _unusable(fs: FS, paths: WizardPaths, marker: PresetMarker) -> SetupResult:
    """The marker's preset does not parse: nothing can be set up from it. A smart reset's saved logins go to the
    login retry, the marker is removed; no record is written, so there is nothing to retry."""
    if marker.mode == "smart":
        hand_preset_logins_to_retry(fs, paths)
    clear_preset_marker(fs, paths)
    return SetupResult(GAVE_UP, marker.name, marker.version, [], [GAVE_UP], [], [], {})


def _give_up(fs: FS, paths: WizardPaths, marker: PresetMarker, preset: Preset, now: Callable[[], str]) -> SetupResult:
    """Past MAX_ATTEMPTS: every part is left to a retry (the record's failed_parts), a smart reset's saved logins go
    to the login retry, and the marker is removed."""
    if marker.mode == "smart":
        hand_preset_logins_to_retry(fs, paths)
    installed = _installed(preset, marker)
    retry = list(marker.parts)
    _write_record(fs, paths, preset, marker, installed, retry, now)
    clear_preset_marker(fs, paths)
    return SetupResult(GAVE_UP, marker.name, marker.version, installed, [GAVE_UP], [], retry, _labels(preset))


def run_preset_setup(
    fs: FS, paths: WizardPaths, ops: PresetOps, km: KeepMap, ui: SetupUI, now: Callable[[], str]
) -> Optional[SetupResult]:
    """Phase B of the preset the marker names (see the module docstring); None when there is no marker.

    Kodi already shutting down: "aborted" at once, nothing done and no attempt counted. Otherwise the attempt is
    counted in the marker before any work (OSError propagates, nothing done). Past MAX_ATTEMPTS, or
    when the marker's preset does not parse, the setup is given up: status "gave_up", failures ["gave_up"] (see
    _give_up, _unusable). Kodi shutting down gives "aborted": the marker stays with the steps done so far, nothing is
    recorded. Otherwise every step runs; the install record is written (InstallRecord: the preset, complete, its
    parts, the installed addons and failed_parts = retry, merged into an existing record of the same preset as
    _write_record says), the marker removed, and the status is "partial" when anything failed, else "ready".

    Failures: "repository"; "replace:<old id>" (files of the old addon stayed); "install:<id>";
    "setting:<language|subtitles|kodi_settings>:<setting id>" (Kodi refused it); "skin:<skin id>" (the switch did not
    hold: no skin settings either); "layout-missing:<addon id>" (the addon is not installed). They are kept in the
    marker, so a resumed run reports those of the earlier runs too. Raises OSError when a state file or an addon's
    settings.xml cannot be read or written; the marker then still says where to go on.
    """
    marker = read_preset_marker(fs, paths)
    if marker is None:
        return None
    try:
        preset = preset_from_dict(marker.preset)
    except PresetError:
        return _unusable(fs, paths, marker)
    if ops.aborting():  # Kodi is shutting down: a start it cuts short must not use up one of the attempts
        return _PhaseB(fs, paths, ops, km, marker, preset).result("aborted")
    marker = dataclasses.replace(marker, attempts=max(marker.attempts, 0) + 1)
    write_preset_marker(fs, paths, marker)
    if marker.attempts > MAX_ATTEMPTS:
        return _give_up(fs, paths, marker, preset, now)

    phase = _PhaseB(fs, paths, ops, km, marker, preset)
    stopped = phase.run(ui)
    if stopped is not None:
        return stopped
    result = phase.result("partial" if phase.marker.failed else "ready")
    _write_record(fs, paths, preset, phase.marker, result.installed, result.retry, now)
    clear_preset_marker(fs, paths)
    return result
