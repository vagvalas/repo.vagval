"""The wizard's screens and actions, and its startup service.

route(sys.argv) runs one plugin call: argv is [base_url, handle, "?action=...&..."]. A screen (home, backups,
maintenance, about) is a directory listing; every other action is what a clicked item does (Kodi runs it
with handle -1) and shows dialogs. service_main() runs once at Kodi start: it finishes a pending install and returns.

What the core does not expect (a bug, a device that answers oddly) never reaches the user as a traceback: route and
service_main log it with xbmc.LOGERROR and show one generic message.

One thing changes the Kodi home at a time: a busy lock on the home window (FIRSTRUN_PROPERTY) says who holds it,
first-start setup (the service, or Maintenance -> Finish setup) or an install, restore or backup. Each of them
refuses to start while it is set, holds it while it runs and clears it at the end; the service skips first start.
"""

import dataclasses
import datetime
import os
import re
from typing import Any, Callable, Dict, List, NamedTuple, Optional, TypeVar
from urllib.parse import parse_qsl

import xbmc
import xbmcgui
import xbmcplugin

from vagval import VERSION
from vagval.core.firstrun import GAVE_UP_FILE, UnfinishedApply, retry_setup, run_first_start, setup_unfinished
from vagval.core.fs import FS
from vagval.core.installer import make_backup, restore_backup
from vagval.core.maintenance import clear_cache, clear_packages, clear_thumbnails
from vagval.core.package import PackageError
from vagval.core.record import WizardPaths, read_pending, read_record
from vagval.core.versions import kodi_major
from vagval.kodi import env as kodi
from vagval.kodi import ui
from vagval.kodi.env import KodiFS, KodiPlatformOps
from vagval.kodi.ui import CR, MB, S, Listing, text

HOME_WINDOW = 10000
# The busy lock: a home window property whose value says who holds it (see the module docstring).
FIRSTRUN_PROPERTY = "vagval.firstrun"
HOLDER_FIRSTRUN = "firstrun"  # first-start setup: the service's Phase B, or Finish setup
HOLDER_INSTALL = "install"  # an install, a restore or a backup
LOG_LINES = 300  # the lines of the Kodi log View the Kodi log shows
_BROWSE_WRITABLE_FOLDER = 3  # Dialog().browse type: ShowAndGetWriteableDirectory
_BACKUP_NAME = re.compile(r"([a-z0-9]+)-(\d{8}-\d{6})\.zip\Z")  # what installer.make_backup names a backup
_PLATFORM_NAMES = {
    "windows": "Windows", "osx": "macOS", "tvos": "tvOS", "ios": "iOS", "android": "Android", "linux": "Linux",
}  # fmt: skip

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
    fs, paths = KodiFS(), ui.wizard_paths()
    if _setup_unfinished(fs, paths):
        listing.add(text(S.FINISH_SETUP), "maint", op="finish_setup")
    listing.add(text(S.BACKUP_RESTORE), "backups", folder=True)
    listing.add(text(S.MAINTENANCE), "maintenance", folder=True)
    listing.add(text(S.ABOUT), "about", folder=True)


def _backups(listing: Listing, params: Params) -> None:
    listing.add(text(S.BACKUP_NOW), "backup_now")
    for backup in _backups_in(KodiFS(), ui.wizard_paths()):
        try:
            date = datetime.datetime.strptime(backup.stamp, "%Y%m%d-%H%M%S").strftime("%Y-%m-%d %H:%M")
        except ValueError:  # a name that only looks like a backup's
            continue
        listing.add(text(S.BACKUP_ROW, label=backup.label, date=date, size=_mb(backup.size)), "restore",
                    path=backup.path)  # fmt: skip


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
    """True when retry_setup would have nothing to run: no usable pending or given-up marker and no usable install
    record (the files read as retry_setup reads them). Raises OSError when one cannot be read."""
    gave_up = dataclasses.replace(paths, pending=os.path.join(paths.data, GAVE_UP_FILE))
    return read_pending(fs, paths) is None and read_pending(fs, gave_up) is None and read_record(fs, paths) is None


def _finish_setup() -> None:
    if _while_holding(HOLDER_FIRSTRUN, _finish_setup_now):
        xbmc.executebuiltin("Container.Refresh")


def _finish_setup_now() -> bool:
    """Run Finish setup; True when it ran (the screens may have changed)."""
    fs, paths = KodiFS(), ui.wizard_paths()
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
    "backups": _backups,
    "maintenance": _maintenance,
    "about": _about,
}  # type: Dict[str, Callable[[Listing, Params], None]]

_ACTIONS = {
    "backup_now": _backup_now,
    "restore": _restore,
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
    """True when first start has something to do (an install to finish, or logins waiting for their addon)."""
    return any(fs.exists(path) for path in (paths.applying, paths.pending, paths.pending_logins))


def _first_start() -> None:
    window = xbmcgui.Window(HOME_WINDOW)
    holder = window.getProperty(FIRSTRUN_PROPERTY)
    if holder:
        ui.log("the wizard is busy (%s); first start does nothing this time" % holder)
        return
    window.setProperty(FIRSTRUN_PROPERTY, HOLDER_FIRSTRUN)
    try:
        fs, paths = KodiFS(), ui.wizard_paths()
        # The keepmap is fetched only when there is work: no network call on an ordinary Kodi start.
        km = ui.load_keepmap(kodi.make_kodi_opener()) if _setup_work(fs, paths) else ui.bundled_keepmap()

        def restore(backup_zip: str) -> None:
            _restore_with(backup_zip, km)

        run_first_start(fs, paths, KodiPlatformOps(), km, restore=restore)
    finally:
        window.clearProperty(FIRSTRUN_PROPERTY)


def service_main() -> None:
    """Kodi start: finish a pending install; then return (not a monitor loop)."""
    try:
        _first_start()
    except Exception:
        ui.show_unexpected("first start")
