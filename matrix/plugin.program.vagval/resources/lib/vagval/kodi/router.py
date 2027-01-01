"""The wizard's screens and actions, and its startup service.

route(sys.argv) runs one plugin call: argv is [base_url, handle, "?action=...&..."]. A screen (home, presets, backups,
maintenance, about) is a directory listing; every other action is what a clicked item does (Kodi runs it
with handle -1) and shows dialogs. service_main() runs once at Kodi start: it finishes a pending install, runs Phase B
of a waiting preset (after a smart reset, or an On top setup Kodi stopped; offline or while Kodi shuts down it waits
for the next start), checks for a preset update once a day, has Kodi check its repositories every 6 hours (the
repo_check setting, also in Maintenance), and returns.

Installing a preset (the "preset" action, spec §6.3-6.4): refused while another preset's setup waits (Finish setup
goes first), then the checklist (everything ticked), the mode question (On top or Smart reset), the question that says
what will happen (ui.show_info: a summary that fits, and the addons and settings in two columns), then Phase A in a
progress dialog. A smart reset closes Kodi and Phase B runs at the next start; On top runs Phase B at once and shows
its result, whose retry button runs the parts that failed again (the "retry" action does the same from Home, refused
too while a setup waits). Maintenance -> Finish setup runs a waiting preset's Phase B in front, like On top.

FULL reset asks twice (the first question, in ui.show_info, says what goes, what stays and that Kodi closes), then
runs behind its automatic backup and closes Kodi. The DNS check asks bash.ws which resolvers answer: all public says
OK; otherwise (the provider's, or a check that could not tell, never OK) the help for this device in a text viewer,
then "Check again?".

What the core does not expect (a bug, a device that answers oddly) never reaches the user as a traceback: route and
service_main log it with xbmc.LOGERROR and show one generic message.

One thing changes the Kodi home at a time: a busy lock on the home window (FIRSTRUN_PROPERTY) says who holds it,
first-start setup (the service, or Maintenance -> Finish setup) or an install, FULL reset, restore or backup. Each of
them refuses to start while it is set, holds it while it runs and clears it at the end; the service skips first start.
A retry a setup's result asks for runs under the lock that setup holds.
"""

import dataclasses
import datetime
import os
import re
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple, TypeVar
from urllib.parse import parse_qsl

import xbmc
import xbmcgui
import xbmcplugin

from vagval import VERSION
from vagval.core.dns import BashWsProbe, DnsProbeError, DnsVerdict, classify, help_platform, help_text
from vagval.core.download import Opener
from vagval.core.firstrun import (
    GAVE_UP_FILE,
    UnfinishedApply,
    apply_unfinished,
    retry_setup,
    run_first_start,
    setup_unfinished,
)
from vagval.core.fs import FS
from vagval.core.installer import (
    BACKUP_NAME,
    BackupGone,
    BackupInUse,
    check_backup_deletable,
    delete_backup,
    full_reset,
    hand_preset_logins_to_retry,
    make_backup,
    restore_backup,
    start_preset,
)
from vagval.core.keepmap import KeepMap
from vagval.core.maintenance import (
    REPO_CHECK_EVERY,
    clear_cache,
    clear_packages,
    clear_thumbnails,
    should_check_updates,
)
from vagval.core.package import PackageError
from vagval.core.presetrun import REPOSITORY_ID, SetupResult, replaced_addons, run_preset_setup
from vagval.core.presets import (
    Preset,
    checklist_rows,
    find_preset,
    find_update,
    installs,
    majors_with_presets,
    preset_from_dict,
    part_keys,
    presets_for_kodi,
    select_parts,
    ticked_from_rows,
)
from vagval.core.record import (
    InstallRecord,
    PresetMarker,
    WizardPaths,
    clear_preset_marker,
    read_json,
    read_pending,
    read_preset_marker,
    read_record,
    write_json,
    write_record,
)
from vagval.core.reset import (
    AddonInfo,
    full_preview,
    installed_addons,
    keep_choice_for,
    smart_keep,
    smart_preview,
    user_facing,
)
from vagval.core.versions import in_range, kodi_major
from vagval.kodi import env as kodi
from vagval.kodi import ui
from vagval.kodi.env import KodiFS, KodiPlatformOps
from vagval.kodi.ui import CR, MB, S, Listing, text

HOME_WINDOW = 10000
# The busy lock: a home window property whose value says who holds it (see the module docstring).
FIRSTRUN_PROPERTY = "vagval.firstrun"
HOLDER_FIRSTRUN = "firstrun"  # first-start setup: the service's Phase B, or Finish setup
HOLDER_INSTALL = "install"  # an install, a FULL reset, a restore or a backup
LOG_LINES = 300  # the lines of the Kodi log View the Kodi log shows
HOME_FETCH_TIMEOUT_S = 5  # Home's catalog fetch (the update row): a stuck network must not hold Home for 30 s
_BROWSE_WRITABLE_FOLDER = 3  # Dialog().browse type: ShowAndGetWriteableDirectory
_BACKUP_NAME = BACKUP_NAME  # what installer.make_backup names a backup
_PLATFORM_NAMES = {
    "windows": "Windows", "osx": "macOS", "tvos": "tvOS", "ios": "iOS", "android": "Android", "linux": "Linux",
    "libreelec": "LibreELEC", "coreelec": "CoreELEC",
}  # fmt: skip
# The DNS help speaks of the device the user changes (About keeps Kodi's own platform names).
_DNS_PLATFORM_NAMES = dict(_PLATFORM_NAMES, tvos="Apple TV", ios="iPhone / iPad")
OWNER_NAME_MAX = 60  # the longest resolver owner name the DNS check shows (bash.ws reports them)
_LABEL_MARKUP = re.compile(r"\[/?[A-Za-z]+[^\[\]]*\]")  # [COLOR red], [/COLOR], [B], [CR], ...
SEPARATOR = "\u2014" * 12  # sets FULL reset apart, last on Home
_MODES = (("on_top", S.MODE_ON_TOP), ("smart", S.MODE_SMART))  # the mode question's answers (installer.PRESET_MODES)

Params = Dict[str, str]
_T = TypeVar("_T")


# ---- small helpers ---------------------------------------------------------------------------------


def _mb(size: int) -> int:
    """Whole MB for a size shown to the user (at least 1 for anything that is not empty)."""
    return max(1, (size + MB // 2) // MB) if size > 0 else 0


def _freed(size: int) -> str:
    return text(S.FREED, mb="%.1f" % (size / float(MB)))


def _setup_unfinished(fs: FS, paths: WizardPaths) -> bool:
    try:
        return setup_unfinished(fs, paths)
    except OSError as exc:
        ui.log("cannot tell whether setup is finished: %s" % ui.describe(exc), xbmc.LOGWARNING)
        return False


def _join(folder: str, name: str) -> str:
    """A file in folder, written with the separator folder uses (Windows paths, smb:// and the like)."""
    sep = "\\" if "\\" in folder and "/" not in folder else "/"
    return folder.rstrip("/\\") + sep + name


def _stamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d-%H%M")


class _Backup(NamedTuple):
    path: str
    label: str
    stamp: str
    size: int


def _backups_in(fs: FS, paths: WizardPaths) -> List[_Backup]:
    """The backups in the wizard's backups folder, newest first."""
    found = []  # type: List[_Backup]
    for name in fs.listdir(paths.backups)[1]:
        match = _BACKUP_NAME.match(name)
        if match:
            path = os.path.join(paths.backups, name)
            found.append(_Backup(path, match.group(1), match.group(2), fs.size(path)))
    return sorted(found, key=lambda b: (b.stamp, b.label), reverse=True)


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _is_listed_backup(fs: FS, paths: WizardPaths, path: str) -> bool:
    """True for a backup zip the Backup / Restore screen lists: the URL could name any file."""
    return (
        bool(path) and _same_path(os.path.dirname(path), paths.backups)
        and bool(_BACKUP_NAME.match(os.path.basename(path))) and fs.exists(path) and not fs.isdir(path)
    )  # fmt: skip


def _record(fs: FS, paths: WizardPaths) -> Optional[InstallRecord]:
    """The install record; None when there is none, it is damaged or it cannot be read (logged)."""
    try:
        return read_record(fs, paths)
    except OSError as exc:
        ui.log("cannot read the install record: %s" % ui.describe(exc), xbmc.LOGWARNING)
        return None


def _retry_parts(record: Optional[InstallRecord], preset: Optional[Preset]) -> List[str]:
    """The record's failed parts that the catalog's preset still has, in part order: what a retry runs. Empty when
    the record is of another preset, or the preset is not in the catalog."""
    if record is None or preset is None or record.build_id != preset.id:
        return []
    return [key for key in part_keys(preset) if key in record.failed_parts]


def _while_holding(holder: str, work: Callable[[], _T]) -> Optional[_T]:
    """Run work holding the busy lock as holder, and return what it returns. When something else holds it, tell the
    user to wait and return None without running work."""
    window = xbmcgui.Window(HOME_WINDOW)
    current = window.getProperty(FIRSTRUN_PROPERTY)
    if current:
        ui.ok(text(S.SETUP_RUNNING) if current == HOLDER_FIRSTRUN else text(S.BUSY))
        return None
    window.setProperty(FIRSTRUN_PROPERTY, holder)
    try:
        return work()
    finally:
        window.clearProperty(FIRSTRUN_PROPERTY)


# ---- screens ---------------------------------------------------------------------------------------


def _home(listing: Listing, params: Params) -> None:
    """Finish setup (when there is setup to finish), the installed preset with its update and its retry, then
    Presets, DNS check, Backup / Restore, Maintenance, About and, set apart, FULL reset. The catalog is fetched only
    when a preset is installed, to compare versions, with a short timeout (HOME_FETCH_TIMEOUT_S); when that fails
    the cached or bundled copy is compared instead. Retry is offered only for failed parts the catalog's preset still
    has."""
    fs, paths = KodiFS(), ui.wizard_paths()
    if _setup_unfinished(fs, paths):
        listing.add(text(S.FINISH_SETUP), "maint", op="finish_setup")
    record = _record(fs, paths)
    if record is not None:
        listing.add(text(S.INSTALLED_PRESET, name=record.name, version=record.version))
        catalog = ui.load_presets(kodi.make_kodi_opener(timeout=HOME_FETCH_TIMEOUT_S))[0]
        update = find_update(presets_for_kodi(catalog, kodi.kodi_version()), record.build_id, record.version)
        if update is not None:
            listing.add(text(S.PRESET_UPDATE, name=update.name, version=update.version), "preset", id=update.id)
        if _retry_parts(record, find_preset(catalog, record.build_id)):
            listing.add(text(S.RETRY_FAILED, name=record.name), "retry", id=record.build_id)
    listing.add(text(S.PRESETS), "presets", folder=True)
    listing.add(text(S.DNS_CHECK), "dns")
    listing.add(text(S.BACKUP_RESTORE), "backups", folder=True)
    listing.add(text(S.MAINTENANCE), "maintenance", folder=True)
    listing.add(text(S.ABOUT), "about", folder=True)
    listing.add(SEPARATOR)
    listing.add("[COLOR red]" + text(S.FULL_RESET) + "[/COLOR]", "full_reset")


def _presets(listing: Listing, params: Params) -> None:
    """The presets for this Kodi, or one line that says why there are none."""
    presets, message, _ = ui.load_presets(kodi.make_kodi_opener())
    if message:
        listing.add(message)
        return
    if not presets:
        listing.add(text(S.NO_PRESETS_AT_ALL))
        return
    version = kodi.kodi_version()
    mine = presets_for_kodi(presets, version)
    if not mine:
        majors = ", ".join(str(major) for major in majors_with_presets(presets))
        listing.add(text(S.NO_PRESETS_FOR, major=kodi_major(version), majors=majors))
        return
    for preset in mine:
        listing.add(text(S.NAME_VERSION, name=preset.name, version=preset.version), "preset",
                    plot=preset.description, id=preset.id)  # fmt: skip


def _backup_date(stamp: str) -> str:
    """A backup's stamp (YYYYmmdd-HHMMSS) as the Backup / Restore screen shows it; "" for a name that only looks like
    a backup's."""
    try:
        return datetime.datetime.strptime(stamp, "%Y%m%d-%H%M%S").strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ""


def _backup_row(backup: _Backup) -> str:
    return text(S.BACKUP_ROW, label=backup.label, date=_backup_date(backup.stamp), size=_mb(backup.size))


def _backups(listing: Listing, params: Params) -> None:
    listing.add(text(S.BACKUP_NOW), "backup_now")
    for backup in _backups_in(KodiFS(), ui.wizard_paths()):
        if not _backup_date(backup.stamp):
            continue
        delete = "RunPlugin(%s)" % listing.url("backup_delete", name=os.path.basename(backup.path))
        listing.add(_backup_row(backup), "backup_open", path=backup.path,
                    context_menu=[(text(S.DELETE), delete)])  # fmt: skip


def _maintenance(listing: Listing, params: Params) -> None:
    for label, op in (
        (S.CLEAR_CACHE, "cache"),
        (S.CLEAR_PACKAGES, "packages"),
        (S.CLEAR_THUMBNAILS, "thumbnails"),
        (S.VIEW_LOG, "viewlog"),
        (S.COPY_LOG, "copylog"),
        (S.FINISH_SETUP, "finish_setup"),
    ):
        listing.add(text(label), "maint", op=op)
    listing.add(text(S.REPO_CHECK_ON if ui.repo_check_wanted() else S.REPO_CHECK_OFF), "maint", op="repo_check")


def _about(listing: Listing, params: Params) -> None:
    version = kodi.kodi_version()
    platform = kodi.detect_platform()
    listing.add(text(S.ABOUT_WIZARD, version=VERSION))
    listing.add(text(S.ABOUT_KODI, major=kodi_major(version), version=version,
                     platform=_PLATFORM_NAMES.get(platform, platform)))  # fmt: skip
    listing.add(text(S.ABOUT_SOURCE))


# ---- actions ---------------------------------------------------------------------------------------


def _backup_now(params: Params) -> None:
    _while_holding(HOLDER_INSTALL, _make_backup_now)


def _make_backup_now() -> None:
    try:
        zip_path = ui.with_progress(lambda progress: make_backup(ui.make_install_env(progress), "manual"))
    except (PackageError, OSError) as exc:
        ui.log("backup failed: %s" % ui.describe(exc), xbmc.LOGWARNING)
        problems = exc.problems if isinstance(exc, PackageError) else [ui.describe(exc)]
        ui.ok(ui.with_detail(text(S.BACKUP_NOT_MADE), problems))
        return
    ui.ok(text(S.BACKUP_SAVED, name=os.path.basename(zip_path)))
    xbmc.executebuiltin("Container.Refresh")


def _restore_with(backup_zip: str, km: Any = None) -> None:
    """Restore backup_zip in a progress dialog and tell how it went (Kodi closes at once when it went through)."""
    outcome = ui.with_progress(lambda progress: restore_backup(ui.make_install_env(progress, km=km), backup_zip))
    ui.show_outcome(outcome, restoring=True)


def _restore(params: Params) -> None:
    _while_holding(HOLDER_INSTALL, lambda: _restore_now(params.get("path", "")))


def _restore_now(path: str) -> None:
    if not _is_listed_backup(KodiFS(), ui.wizard_paths(), path):
        ui.ok(text(S.BACKUP_GONE))
        return
    if ui.yesno(ui.with_closing_note(text(S.CONFIRM_RESTORE))):
        _restore_with(path)


def _backup_open(params: Params) -> None:
    """A backup row was selected: restore it or delete it."""
    fs, paths, path = KodiFS(), ui.wizard_paths(), params.get("path", "")
    if not _is_listed_backup(fs, paths, path):
        ui.ok(text(S.BACKUP_GONE))
        return
    backup = next((b for b in _backups_in(fs, paths) if _same_path(b.path, path)), None)
    if backup is None:
        ui.ok(text(S.BACKUP_GONE))
        return
    choice = xbmcgui.Dialog().select(_backup_row(backup), [text(S.RESTORE), text(S.DELETE)])
    if choice == 0:
        _restore(params)
    elif choice == 1:
        _backup_delete({"name": os.path.basename(path)})


def _backup_delete(params: Params) -> None:
    _while_holding(HOLDER_INSTALL, lambda: _delete_backup_now(params.get("name", "")))


def _delete_backup_now(name: str) -> None:
    """Delete a listed backup once the user says yes; one an unfinished reset needs is refused before the question.
    Sidecars that could not be deleted go to the log."""
    fs, paths = KodiFS(), ui.wizard_paths()
    if not _is_listed_backup(fs, paths, os.path.join(paths.backups, name)) or os.path.basename(name) != name:
        ui.ok(text(S.BACKUP_GONE))
        return
    if not _run_backup_step(lambda: check_backup_deletable(fs, paths, name)):
        return
    if not ui.yesno(text(S.CONFIRM_DELETE_BACKUP)):
        return
    left = []  # type: List[str]
    if not _run_backup_step(lambda: left.extend(delete_backup(fs, paths, name))):
        return
    for path in left:
        ui.log("a deleted backup left %s behind: it could not be deleted" % path, xbmc.LOGWARNING)
    ui.notify(text(S.BACKUP_DELETED))
    xbmc.executebuiltin("Container.Refresh")


def _run_backup_step(work: Callable[[], Any]) -> bool:
    """Run work (installer.check_backup_deletable or delete_backup); False, once the user is told why, when it refused
    (BackupGone, BackupInUse) or failed (OSError)."""
    try:
        work()
    except BackupGone:
        ui.ok(text(S.BACKUP_GONE))
        return False
    except BackupInUse as exc:
        ui.log("a backup was not deleted: %s" % exc, xbmc.LOGWARNING)
        ui.ok(text(S.BACKUP_IN_USE))
        return False
    except OSError as exc:
        ui.log("deleting a backup failed: %s" % ui.describe(exc), xbmc.LOGWARNING)
        ui.ok(ui.with_detail(text(S.UNEXPECTED), [ui.describe(exc)]))
        return False
    return True


def _full_reset(params: Params) -> None:
    _while_holding(HOLDER_INSTALL, _full_reset_now)


def _full_reset_now() -> None:
    """Ask (the first question says what goes and what stays, and that Kodi closes: _confirm_full_reset), then, when
    the user already has a backup, whether to make a new one; then a last question that says which it is; then the
    FULL reset in a progress dialog and how it went: Kodi closes at once when it went through. With no backup at all
    one is always made."""
    if not _confirm_full_reset():
        return
    existing = [b for b in _backups_in(KodiFS(), ui.wizard_paths()) if _backup_date(b.stamp)]
    backup = True
    if existing:
        question = text(S.FULL_RESET_BACKUP_Q, count=len(existing), date=_backup_date(existing[0].stamp))
        backup = ui.yesno(question, yeslabel=text(S.MAKE_BACKUP), nolabel=text(S.NO_BACKUP))
    if not ui.yesno(text(S.CONFIRM_FULL_RESET_AGAIN if backup else S.CONFIRM_FULL_RESET_NO_BACKUP)):
        return
    ui.show_outcome(ui.with_progress(lambda progress: full_reset(ui.make_install_env(progress), backup=backup)))


def _confirm_full_reset() -> bool:
    """The first FULL reset question, in the information dialog: the addons it removes (reset.full_preview, by name,
    the helpers counted) and what stays (the wizard and the repository, this device's system addons when it has some,
    the device settings), that Kodi closes at the end; Continue or Cancel, Cancel focused. True for Continue. The
    addons are read behind Kodi's busy dialog (ui.busy), closed before the question opens."""
    with ui.busy():  # reading every addon.xml can take a while on a slow device
        installed = installed_addons(KodiFS(), ui.wizard_paths().home)
        removed, system = full_preview(installed)
    stays = [text(S.STAYS_WIZARD)] + ([text(S.STAYS_SYSTEM, count=len(system))] if system else [])
    stays.append(text(S.STAYS_DEVICE))
    answer = ui.show_info(
        text(S.FULL_HEADING), ui.with_closing_note(text(S.FULL_SUMMARY)),
        text(S.COL_REMOVED, count=len(removed)), _addon_lines(installed, removed),
        text(S.COL_STAYS, count=len(stays)), stays, text(S.CONTINUE), text(S.CANCEL), focus_secondary=True,
    )  # fmt: skip
    return answer is True


def _addon_lines(installed: Dict[str, AddonInfo], ids: List[str]) -> List[str]:
    """Installed addons (ids as reset.smart_preview and full_preview give them) as a column reads them: the ones a user
    knows (reset.user_facing) by name (AddonInfo.label), sorted ignoring case, then one S.HELPERS line counting the
    rest, when there are any."""
    infos = [installed[addon_id.lower()] for addon_id in ids]
    names = sorted((info.label for info in infos if user_facing(info.addon_id)), key=str.lower)
    helpers = len(infos) - len(names)
    return names + ([text(S.HELPERS, count=helpers)] if helpers else [])


# ---- the DNS check ---------------------------------------------------------------------------------


def _plain_name(name: str) -> str:
    """A resolver owner's name as bash.ws reports it, made safe to show: Kodi label markup ([COLOR red], [B], [CR], ...)
    and any other square bracket removed, the spaces made single, cut to OWNER_NAME_MAX characters ("?" when nothing
    is left)."""
    plain = " ".join(_LABEL_MARKUP.sub("", name).replace("[", "").replace("]", "").split())
    if len(plain) > OWNER_NAME_MAX:
        plain = plain[:OWNER_NAME_MAX - 1].rstrip() + "\u2026"
    return plain or "?"


def _shown_names(names: Iterable[str]) -> str:
    """The resolver names of a verdict as the DNS texts show them: each made plain, each once, the list capped."""
    return ", ".join(ui.capped(list(dict.fromkeys(_plain_name(name) for name in names))))


def _dns(params: Params) -> None:
    """The DNS check: OK (all public) ends it; otherwise the advice and the help for this device, then "Check
    again?", whose yes checks again."""
    while True:
        verdict, advice = _check_dns()
        if verdict.status == "ok":
            ui.ok(text(S.DNS_OK, names=_shown_names(verdict.public)))
            return
        xbmcgui.Dialog().textviewer(text(S.DNS_CHECK), advice)
        if not ui.yesno(text(S.DNS_AGAIN)):
            return


def _check_dns() -> Tuple[DnsVerdict, str]:
    """(verdict, advice), found with a progress dialog on screen: which resolvers answer for this connection
    (dns.BashWsProbe), and unless they are all public, what to tell the user with the help for this device. A probe
    that cannot tell (bash.ws down or blocked, an unexpected answer, no DNS rows) is status "unknown", never "ok"."""
    opener = kodi.make_kodi_opener()
    dialog = xbmcgui.DialogProgress()
    dialog.create(text(S.TITLE), text(S.DNS_CHECKING))
    try:
        try:
            verdict = classify(BashWsProbe(opener, kodi.lookup_host).resolvers())
        except DnsProbeError as exc:
            ui.log("the DNS check could not run: %s" % exc, xbmc.LOGWARNING)
            verdict = DnsVerdict("unknown", (), ())
        else:
            if verdict.status == "unknown":
                ui.log("the DNS check could not tell: bash.ws reported no DNS resolver", xbmc.LOGWARNING)
        if verdict.status == "ok":
            return verdict, ""
        return verdict, _dns_advice(verdict, opener)
    finally:
        dialog.close()


def _dns_advice(verdict: DnsVerdict, opener: Opener) -> str:
    """S.DNS_PROVIDER (the provider's resolvers) or S.DNS_FAILED (the check could not tell), naming this device, then
    the help for it: LibreELEC and CoreELEC told from other Linux by /etc/os-release, in Kodi's language."""
    platform = kodi.detect_platform()
    where = help_platform(platform, kodi.read_os_release() if platform == "linux" else "")
    name = _DNS_PLATFORM_NAMES.get(where, where)
    if verdict.status == "provider":
        lead = text(S.DNS_PROVIDER, names=_shown_names(verdict.providers), platform=name)
    else:
        lead = text(S.DNS_FAILED, platform=name)
    return lead + "\n\n" + help_text(ui.load_dns_help(opener), where, kodi.ui_language())


# ---- installing a preset ---------------------------------------------------------------------------


def _preset(params: Params) -> None:
    _while_holding(HOLDER_INSTALL, lambda: _install_preset(params.get("id", "")))


def _installs(preset: Preset, parts: List[str]) -> List[str]:
    """The addons the parts install through Kodi (the language resource, the skin, the addons), never the English
    that comes with Kodi (presets.installs)."""
    return installs(select_parts(preset, parts))


def _install_refusal(preset: Preset, parts: List[str], fetch_error: str, ops: KodiPlatformOps) -> Optional[int]:
    """Why parts cannot be installed now (the S id to show), or None: installs need the network and the VagVal
    repository. Parts that install nothing (settings, the bundled English) are never refused."""
    if not _installs(preset, parts):
        return None
    if fetch_error == "network":
        return S.OFFLINE
    if not ops.has_addon(REPOSITORY_ID):
        return S.NO_REPOSITORY
    return None


def _confirm(preset: Preset, parts: List[str], mode: str, ops: KodiPlatformOps) -> bool:
    """The question that says what the mode will do, in the information dialog; True when the user says Continue."""
    if mode == "on_top":
        return _confirm_on_top(preset, parts)
    return _confirm_smart(preset, parts, ops)


def _confirm_on_top(preset: Preset, parts: List[str]) -> bool:
    """On top: nothing is removed, or the old addons its replace steps remove (presetrun.replaced_addons) are named;
    the ticked addons it installs (by the preset's name, as the checklist lists them) and the ticked settings it
    applies (as the checklist labels them); Continue or Cancel, Continue focused."""
    chosen = select_parts(preset, parts)
    replaced = replaced_addons(KodiFS(), ui.wizard_paths().home, chosen)
    summary = text(S.ON_TOP_REPLACES_SUMMARY, names=", ".join(replaced)) if replaced else text(S.ON_TOP_SUMMARY)
    rows = checklist_rows(chosen)
    addons = [row.subject for row in rows if row.kind == "addon"]
    settings = ui.checklist_labels([row for row in rows if row.kind not in ("category", "addon")])
    answer = ui.show_info(
        text(S.ON_TOP_HEADING, name=preset.name), summary, text(S.COL_INSTALLS, count=len(addons)), addons,
        text(S.COL_SETTINGS), settings, text(S.CONTINUE), text(S.CANCEL),
    )  # fmt: skip
    return answer is True


def _confirm_smart(preset: Preset, parts: List[str], ops: KodiPlatformOps) -> bool:
    """Smart reset: a backup comes first and what stays of Kodi's own, that Kodi closes at the end; the addons it
    removes and the ones it keeps because the user left them unticked (reset.smart_preview, by name, the helpers
    counted: _addon_lines), read behind Kodi's busy dialog (ui.busy); Continue or Cancel, Cancel focused."""
    with ui.busy():  # reading every addon.xml can take a while on a slow device
        installed = installed_addons(KodiFS(), ui.wizard_paths().home)
        keep = smart_keep(installed, keep_choice_for(preset, parts, ops.current_skin()))
        removed, kept = smart_preview(installed, keep)
    answer = ui.show_info(
        text(S.SMART_HEADING, name=preset.name), ui.with_closing_note(text(S.SMART_SUMMARY)),
        text(S.COL_REMOVED, count=len(removed)), _addon_lines(installed, removed),
        text(S.COL_STAYS, count=len(kept)), _addon_lines(installed, kept), text(S.CONTINUE), text(S.CANCEL),
        focus_secondary=True,
    )  # fmt: skip
    return answer is True


def _setup_waits(fs: FS, paths: WizardPaths) -> bool:
    """True, once the user is told (S.FINISH_SETUP_FIRST, naming the waiting preset, by its id when it has no name),
    when a preset's setup still waits: a usable marker (a damaged one never runs, so it does not count). A new preset
    or a retry would write its own marker over it."""
    marker = read_preset_marker(fs, paths)
    if marker is None:
        return False
    ui.ok(text(S.FINISH_SETUP_FIRST, name=marker.name or marker.preset_id))
    return True


def _install_preset(preset_id: str) -> None:
    """The preset flow (see the module docstring); runs holding the busy lock."""
    if _setup_waits(KodiFS(), ui.wizard_paths()):
        return
    opener = kodi.make_kodi_opener()
    presets, message, fetch_error = ui.load_presets(opener)
    if message:
        ui.ok(message)
        return
    preset = find_preset(presets, preset_id)
    if preset is None:
        ui.ok(text(S.PRESET_GONE))
        return
    if not in_range(kodi.kodi_version(), preset.kodi_min, preset.kodi_max):
        ui.ok(text(S.WRONG_KODI))
        return
    rows = checklist_rows(preset)
    selected = ui.choose_parts(text(S.CHECKLIST), ui.checklist_labels(rows), [row.kind for row in rows],
                               list(range(len(rows))))  # fmt: skip
    if selected is None:
        return
    ticked = ticked_from_rows(rows, selected)
    if not ticked:
        ui.ok(text(S.NOTHING_TICKED))
        return
    choice = xbmcgui.Dialog().select(text(S.MODE), [text(label) for _, label in _MODES])
    if not 0 <= choice < len(_MODES):
        return
    mode = _MODES[choice][0]
    parts = [key for key in part_keys(preset) if key in ticked]
    ops = KodiPlatformOps()
    refusal = _install_refusal(preset, parts, fetch_error, ops)
    if refusal is not None:
        ui.ok(text(refusal))
        return
    if not _confirm(preset, parts, mode, ops):
        return
    km = ui.load_keepmap(opener)
    outcome = ui.with_progress(lambda progress: start_preset(
        ui.make_install_env(progress, opener, km), preset, parts, mode, ops.current_skin()))  # fmt: skip
    if mode == "smart" or not outcome.ok:
        ui.show_outcome(outcome)  # a smart reset that went through closes Kodi: Phase B runs at the next start
        return
    if _show_result(_run_setup(ops, km, ui.ProgressSetupUI)):
        _retry_now(preset.id)


def _run_setup(ops: KodiPlatformOps, km: KeepMap, setup_ui: Callable[[], ui.DialogSetupUI]) -> Optional[SetupResult]:
    """Run Phase B of the waiting preset with its steps in setup_ui() (ui.ProgressSetupUI or ui.BackgroundSetupUI),
    whose dialog is closed whatever happens; None when no preset waits."""
    progress = setup_ui()
    try:
        return run_preset_setup(KodiFS(), ui.wizard_paths(), ops, km, progress, ui.now_text)
    finally:
        progress.close()


def _show_result(result: Optional[SetupResult]) -> bool:
    """Show a setup's result (none when no setup ran); True when the user wants the failed parts retried now."""
    return result is not None and ui.show_setup_result(result)


def _setup_then_retry(preset_id: str, ops: KodiPlatformOps, km: KeepMap,
                      setup_ui: Callable[[], ui.DialogSetupUI]) -> None:  # fmt: skip
    """Phase B of the waiting preset (preset_id) in setup_ui(), then its result; the result's retry button runs the
    failed parts again (_retry_now), under the lock the caller holds. An aborted setup shows nothing."""
    if _show_result(_run_setup(ops, km, setup_ui)):
        _retry_now(preset_id)


def _drop_damaged_marker(fs: FS, paths: WizardPaths) -> None:
    """A preset marker that is there but does not read as one (damaged) can never run, and would keep Finish setup
    waiting for good: it is removed (logged at LOGWARNING), and the logins a smart reset saved for its Phase B go to
    the login retry first (never orphaned). One that cannot be read at all is left for the next try."""
    try:
        if not fs.exists(paths.preset_marker) or read_preset_marker(fs, paths) is not None:
            return
        ui.log("%s is damaged and can never run: removing it" % paths.preset_marker, xbmc.LOGWARNING)
        hand_preset_logins_to_retry(fs, paths)
        clear_preset_marker(fs, paths)
    except OSError as exc:
        ui.log("cannot remove the damaged preset marker: %s" % ui.describe(exc), xbmc.LOGWARNING)


def _retry(params: Params) -> None:
    """Home's retry: refused while a preset's setup waits (_setup_waits), like a new preset."""
    def work() -> None:
        if not _setup_waits(KodiFS(), ui.wizard_paths()):
            _retry_now(params.get("id", ""))

    _while_holding(HOLDER_INSTALL, work)


def _retry_now(preset_id: str) -> None:
    """Run the parts of the installed preset that failed again, On top: the install record's failed_parts that the
    catalog's preset still has (the record keeps the failures of earlier runs too). Then the result; its retry button
    runs this again. Takes no lock: the caller holds it."""
    opener = kodi.make_kodi_opener()
    ops = KodiPlatformOps()
    km = None  # type: Optional[KeepMap]
    while True:
        presets, message, fetch_error = ui.load_presets(opener)
        if message:
            ui.ok(message)
            return
        preset = find_preset(presets, preset_id)
        if preset is None:
            ui.ok(text(S.PRESET_GONE))
            return
        fs, paths = KodiFS(), ui.wizard_paths()
        record = _record(fs, paths)
        parts = _retry_parts(record, preset)
        if record is not None and record.build_id == preset_id and set(record.failed_parts) - set(parts):
            _forget_dropped_parts(fs, paths, record, parts)
        if not parts:  # Home was listed before the last run: show it as it is now
            ui.log("retry of %s: nothing to retry" % preset_id)
            xbmc.executebuiltin("Container.Refresh")
            return
        refusal = _install_refusal(preset, parts, fetch_error, ops)
        if refusal is not None:
            ui.ok(text(refusal))
            return
        km = km if km is not None else ui.load_keepmap(opener)
        outcome = ui.with_progress(lambda progress: start_preset(
            ui.make_install_env(progress, opener, km), preset, parts, "on_top", ops.current_skin()))  # fmt: skip
        if not outcome.ok:
            ui.show_outcome(outcome)
            return
        if not _show_result(_run_setup(ops, km, ui.ProgressSetupUI)):
            return


def _forget_dropped_parts(fs: FS, paths: WizardPaths, record: InstallRecord, kept: List[str]) -> None:
    """The record keeps only the failed parts the catalog's preset still has (kept): the others can never be
    retried, and Home would offer them for good. Not saved: logged, the retry goes on."""
    ui.log("retry of %s: forgetting the failed parts the preset no longer has: %s" % (
        record.build_id, ", ".join(key for key in record.failed_parts if key not in kept)))  # fmt: skip
    try:
        write_record(fs, paths, dataclasses.replace(record, failed_parts=list(kept)))
    except OSError as exc:
        ui.log("cannot save the install record: %s" % ui.describe(exc), xbmc.LOGWARNING)


def _clear_cache() -> None:
    ui.ok(_freed(clear_cache(KodiFS(), ui.temp_folder())))


def _clear_packages() -> None:
    ui.ok(_freed(clear_packages(KodiFS(), ui.home_folder())))


def _clear_thumbnails() -> None:
    freed = clear_thumbnails(KodiFS(), ui.home_folder())
    ui.close_kodi(_freed(freed) + CR + text(S.THUMBNAILS_CLOSE))


def _view_log() -> None:
    fs, path = KodiFS(), kodi.log_path()
    if not fs.exists(path):
        ui.ok(text(S.LOG_MISSING))
        return
    lines = fs.read_bytes(path).decode("utf-8", "replace").splitlines()[-LOG_LINES:]
    xbmcgui.Dialog().textviewer(text(S.KODI_LOG), "\n".join(lines), True)


def _copy_log() -> None:
    fs, log = KodiFS(), kodi.log_path()
    if not fs.exists(log):
        ui.ok(text(S.LOG_MISSING))
        return
    folder = xbmcgui.Dialog().browse(_BROWSE_WRITABLE_FOLDER, text(S.COPY_LOG_TO), "files")
    if not folder:
        return
    stamp = _stamp()
    old = os.path.join(os.path.dirname(log), "kodi.old.log")
    try:
        fs.copy(log, _join(folder, "kodi-%s.log" % stamp))
        if fs.exists(old):
            fs.copy(old, _join(folder, "kodi-old-%s.log" % stamp))
    except OSError as exc:
        ui.log("copy log failed: %s" % ui.describe(exc), xbmc.LOGWARNING)
        ui.ok(ui.with_detail(text(S.LOG_NOT_COPIED), ui.describe(exc)))
        return
    ui.ok(text(S.LOG_COPIED, folder=folder))


def _nothing_to_finish(fs: FS, paths: WizardPaths) -> bool:
    """True when retry_setup would have nothing to run: no usable pending or given-up marker, and no usable install
    record of a build (the files read as retry_setup reads them). A preset's record (it has parts) is not one: a
    preset's setup lives in its marker, so v2's build setup has nothing to do for it, unless the record lists binary
    addons that failed (a restore's first start could not install them). Raises OSError when one cannot be read."""
    gave_up = dataclasses.replace(paths, pending=os.path.join(paths.data, GAVE_UP_FILE))
    if read_pending(fs, paths) is not None or read_pending(fs, gave_up) is not None:
        return False
    record = read_record(fs, paths)
    return record is None or (bool(record.parts) and not record.failed_binaries)


def _installs_left(marker: PresetMarker, ops: KodiPlatformOps) -> bool:
    """True when the waiting preset still has an addon to install through Kodi (not done, not there yet). A marker
    whose preset does not parse says False: the run itself gives it up."""
    try:
        preset = preset_from_dict(marker.preset)
    except ValueError:
        return False
    return any(
        "install:" + addon_id not in marker.done and not ops.has_addon(addon_id) for addon_id in installs(preset)
    )


def _toggle_repo_check() -> None:
    """Switch the repo_check setting. It counts at once for the time Kodi stays open, and from the next start."""
    on = not ui.repo_check_wanted()
    ui.set_repo_check(on)
    if on and kodi.wants_addon_updates():
        kodi.check_repositories_every(REPO_CHECK_EVERY)
    else:
        kodi.stop_checking_repositories()
    xbmc.executebuiltin("Container.Refresh")


def _finish_setup() -> None:
    if _while_holding(HOLDER_FIRSTRUN, _finish_setup_now):
        xbmc.executebuiltin("Container.Refresh")


def _finish_setup_now() -> bool:
    """Run Finish setup; True when it ran (the screens may have changed). A waiting preset runs its Phase B in front
    (refused while a reset is unfinished: the next Kodi start offers its backup), with its result and the retry the
    result asks for, under the lock Finish setup holds; otherwise v2's retry_setup runs."""
    fs, paths = KodiFS(), ui.wizard_paths()
    _drop_damaged_marker(fs, paths)
    marker = read_preset_marker(fs, paths)
    if marker is not None:
        if apply_unfinished(fs, paths):
            ui.ok(text(S.UNFINISHED_INSTALL))
            return False
        ops = KodiPlatformOps()
        km, fetch_error = ui.load_keepmap_and_fetch_error(kodi.make_kodi_opener())
        if fetch_error == "network" and _installs_left(marker, ops):  # they could only time out: the marker stays as it is
            ui.ok(text(S.OFFLINE))
            return False
        _setup_then_retry(marker.preset_id, ops, km, ui.ProgressSetupUI)
        return True
    # Decided before the run: a ValueError from inside it is a failure of the run, for the route boundary.
    if _nothing_to_finish(fs, paths):
        ui.ok(text(S.NOTHING_TO_FINISH))
        return False
    km = ui.load_keepmap(kodi.make_kodi_opener())
    ui.notify(text(S.FINISHING))
    try:
        retry_setup(fs, paths, KodiPlatformOps(), km)  # shows its own summary
    except UnfinishedApply:
        ui.ok(text(S.UNFINISHED_INSTALL))
        return False
    return True


_MAINTENANCE = {
    "cache": _clear_cache,
    "packages": _clear_packages,
    "thumbnails": _clear_thumbnails,
    "viewlog": _view_log,
    "copylog": _copy_log,
    "finish_setup": _finish_setup,
    "repo_check": _toggle_repo_check,
}  # type: Dict[str, Callable[[], None]]


def _maint(params: Params) -> None:
    op = _MAINTENANCE.get(params.get("op", ""))
    if op is None:
        ui.log("maint: unknown op %r" % params.get("op", ""), xbmc.LOGWARNING)
        return
    op()


def _noop(params: Params) -> None:
    """An item that only shows something."""


_SCREENS = {
    "home": _home,
    "presets": _presets,
    "backups": _backups,
    "maintenance": _maintenance,
    "about": _about,
}  # type: Dict[str, Callable[[Listing, Params], None]]

_ACTIONS = {
    "preset": _preset,
    "retry": _retry,
    "backup_now": _backup_now,
    "restore": _restore,
    "backup_open": _backup_open,
    "backup_delete": _backup_delete,
    "full_reset": _full_reset,
    "dns": _dns,
    "maint": _maint,
    "noop": _noop,
}  # type: Dict[str, Callable[[Params], None]]


# ---- the entry points ------------------------------------------------------------------------------


def _show(name: str, screen: Callable[[Listing, Params], None], listing: Listing, params: Params) -> None:
    try:
        screen(listing, params)
        failed = False
    except Exception:
        failed = True
        ui.log_exception("the %s screen" % name)
    if listing.handle >= 0:
        xbmcplugin.endOfDirectory(listing.handle, succeeded=not failed, cacheToDisc=False)
    if failed:  # once the listing is closed, so the message is not stuck behind Kodi's busy dialog
        ui.ok(text(S.UNEXPECTED))


def route(argv: List[str]) -> None:
    """Run one plugin call; argv is sys.argv ([base_url, handle, "?query"])."""
    base_url = argv[0] if argv else ""
    try:
        handle = int(argv[1])
    except (IndexError, ValueError):
        handle = -1
    params = dict(parse_qsl((argv[2] if len(argv) > 2 else "").lstrip("?")))
    action = params.pop("action", "") or "home"
    screen = _SCREENS.get(action)
    if screen is not None:
        _show(action, screen, Listing(base_url, handle), params)
        return
    if handle >= 0:  # an action is not a listing; never leave Kodi waiting for one
        xbmcplugin.endOfDirectory(handle, succeeded=False, cacheToDisc=False)
    command = _ACTIONS.get(action)
    if command is None:
        ui.log("unknown action %r" % action, xbmc.LOGWARNING)
        return
    try:
        command(params)
    except Exception:
        ui.show_unexpected(action)


# ---- the startup service ---------------------------------------------------------------------------


def _setup_work(fs: FS, paths: WizardPaths) -> bool:
    """True when first start has something to do (an install to finish, a preset's Phase B, or logins waiting for
    their addon)."""
    return any(fs.exists(path) for path in (paths.applying, paths.pending, paths.pending_logins, paths.preset_marker))


def _first_start() -> None:
    """Holding the busy lock: v2's first start (an install or restore to finish, an interrupted change to offer the
    backup of), then, unless that found an interrupted change, Phase B of a waiting preset in the background. Phase B
    waits for the next start, with no attempt counted, while Kodi shuts down, and while the device is offline (the
    keepmap fetch failed with "network", as the preset flow tells it): a notification says so."""
    window = xbmcgui.Window(HOME_WINDOW)
    holder = window.getProperty(FIRSTRUN_PROPERTY)
    if holder:
        ui.log("the wizard is busy (%s); first start does nothing this time" % holder)
        return
    window.setProperty(FIRSTRUN_PROPERTY, HOLDER_FIRSTRUN)
    try:
        fs, paths = KodiFS(), ui.wizard_paths()
        # The keepmap is fetched only when there is work: no network call on an ordinary Kodi start.
        if _setup_work(fs, paths):
            km, fetch_error = ui.load_keepmap_and_fetch_error(kodi.make_kodi_opener())
        else:
            km, fetch_error = ui.bundled_keepmap(), ""

        def restore(backup_zip: str) -> None:
            _restore_with(backup_zip, km)

        _drop_damaged_marker(fs, paths)
        ops = KodiPlatformOps()
        first = run_first_start(fs, paths, ops, km, restore=restore)
        if first is not None and first.status == "interrupted":
            return  # the waiting preset was forgotten with the change it belonged to
        if (first is not None and first.status == "aborted") or ops.aborting():
            return  # Kodi is shutting down: Phase B starts at the next start, with no attempt used up
        marker = read_preset_marker(fs, paths)
        if marker is None:
            return
        if fetch_error == "network":  # its installs could only time out: the attempt is kept for a start online
            ui.log("offline: the setup of %s waits for the next start" % marker.preset_id)
            ui.notify(text(S.SETUP_WAITS_OFFLINE))
            return
        _setup_then_retry(marker.preset_id, ops, km, ui.BackgroundSetupUI)
    finally:
        window.clearProperty(FIRSTRUN_PROPERTY)


def _read_state(fs: FS, paths: WizardPaths) -> Dict[str, Any]:
    try:
        return read_json(fs, paths.settings_state) or {}
    except OSError as exc:
        ui.log("cannot read %s: %s" % (paths.settings_state, ui.describe(exc)), xbmc.LOGWARNING)
        return {}


def _update_check() -> None:
    """Once a day: a notification when the catalog has a newer version of the installed preset for this Kodi. Not
    while Kodi is shutting down."""
    if xbmc.Monitor().abortRequested():
        return
    fs, paths = KodiFS(), ui.wizard_paths()
    record = _record(fs, paths)
    if record is None:
        return
    state = _read_state(fs, paths)
    last = state.get("last_update_check")
    now = datetime.datetime.now().replace(microsecond=0).isoformat()
    if not should_check_updates(last if isinstance(last, str) else "", now):
        return
    state["last_update_check"] = now  # an attempt counts, online or not: never more than once a day
    try:
        write_json(fs, paths.settings_state, state)
    except OSError as exc:
        ui.log("cannot write %s: %s" % (paths.settings_state, ui.describe(exc)), xbmc.LOGWARNING)
    catalog = ui.load_presets(kodi.make_kodi_opener())[0]
    update = find_update(presets_for_kodi(catalog, kodi.kodi_version()), record.build_id, record.version)
    if update is not None:
        ui.notify(text(S.UPDATE_NOTICE, name=update.name, version=update.version))


def _repo_check() -> None:
    """Have Kodi look for addon updates: now, unless the wizard did in the last 6 h, and every 6 h while it stays
    open. Kodi's official repository asks for the same, and Kodi then checks every repository; this covers a Kodi
    where it is off, which checks once in 24 h. Not when the repo_check setting is off, when Kodi is set to never check, or while
    it is shutting down."""
    if xbmc.Monitor().abortRequested() or not ui.repo_check_wanted() or not kodi.wants_addon_updates():
        return
    fs, paths = KodiFS(), ui.wizard_paths()
    state = _read_state(fs, paths)
    last = state.get("last_repo_check")
    now = datetime.datetime.now().replace(microsecond=0).isoformat()
    if should_check_updates(last if isinstance(last, str) else "", now, REPO_CHECK_EVERY):
        kodi.check_repositories()
        state["last_repo_check"] = now
        try:
            write_json(fs, paths.settings_state, state)
        except OSError as exc:
            ui.log("cannot write %s: %s" % (paths.settings_state, ui.describe(exc)), xbmc.LOGWARNING)
    kodi.check_repositories_every(REPO_CHECK_EVERY)


def service_main() -> None:
    """Kodi start: finish a pending install and a waiting preset's setup, then the daily update check and the check of
    the repositories; then return (not a monitor loop). A failure of one never stops the next."""
    try:
        _first_start()
    except Exception:
        ui.show_unexpected("first start")
    try:
        _update_check()
    except Exception:  # a background check: logged, never shown
        ui.log_exception("the update check")
    try:
        _repo_check()
    except Exception:
        ui.log_exception("the check of the repositories")
