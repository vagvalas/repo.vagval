"""Maintenance: clear Kodi's cache, downloaded addon packages and thumbnails; time the startup update check.

Each clear_* returns the bytes it freed: only what was really removed counts (Windows keeps open files locked, so
some may stay). The folders cleared are kept, only their content goes. All file I/O goes through the FS passed in.
Pure Python, no Kodi imports.
"""

import datetime
import os
import re
from typing import Callable

from .fs import FS

UPDATE_CHECK_EVERY = datetime.timedelta(hours=24)
REPO_CHECK_EVERY = datetime.timedelta(hours=6)  # as often as Kodi's official repository asks for

_TEXTURES_DB = re.compile(r"Textures.*\.db(-journal|-wal|-shm)?\Z", re.IGNORECASE)


def _is_log(name: str) -> bool:
    return name.lower().endswith(".log")


def _tree_size(fs: FS, path: str) -> int:
    return sum(fs.size(os.path.join(path, *rel.split("/"))) for rel in fs.walk_files(path))


def _remove_file(fs: FS, path: str) -> int:
    size = fs.size(path)
    return size if fs.delete(path) else 0


def _clear_folder(fs: FS, folder: str, keep: Callable[[str], bool]) -> int:
    """Remove everything below folder except the files whose name keep() accepts (and the folders holding them)."""
    freed = 0
    dirs, files = fs.listdir(folder)
    for name in files:
        if not keep(name):
            freed += _remove_file(fs, os.path.join(folder, name))
    for name in dirs:
        sub = os.path.join(folder, name)
        if any(keep(rel.rsplit("/", 1)[-1]) for rel in fs.walk_files(sub)):
            freed += _clear_folder(fs, sub, keep)
        else:
            before = _tree_size(fs, sub)
            fs.rmtree(sub)
            freed += before - _tree_size(fs, sub)
    return freed


def clear_cache(fs: FS, temp_dir: str) -> int:
    """Empty Kodi's temp folder (special://temp). Logs (*.log) stay: on Linux kodi.log lives there."""
    return _clear_folder(fs, temp_dir, _is_log)


def clear_packages(fs: FS, home: str) -> int:
    """Empty addons/packages/, where Kodi keeps the zip of every addon it downloaded."""
    return _clear_folder(fs, os.path.join(home, "addons", "packages"), lambda name: False)


def clear_thumbnails(fs: FS, home: str) -> int:
    """Empty userdata/Thumbnails/ and remove the texture database (userdata/Database/Textures*.db and its journal
    files) that points into it. Kodi holds the database open, so the caller closes Kodi afterwards to rebuild both."""
    userdata = os.path.join(home, "userdata")
    freed = _clear_folder(fs, os.path.join(userdata, "Thumbnails"), lambda name: False)
    database = os.path.join(userdata, "Database")
    for name in fs.listdir(database)[1]:
        if _TEXTURES_DB.match(name):
            freed += _remove_file(fs, os.path.join(database, name))
    return freed


def _parse_iso(value: str) -> datetime.datetime:
    """An ISO 8601 date and time; a trailing "Z" is read as UTC (Python 3.8's fromisoformat does not take it)."""
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.datetime.fromisoformat(value)


def should_check_updates(last_iso: str, now_iso: str, every: datetime.timedelta = UPDATE_CHECK_EVERY) -> bool:
    """True when a check is due: no valid last check, or it was `every` (24 h) or more before now.

    A last check that cannot be compared with now (in the future after a clock change, or one with a time zone and
    the other without) counts as invalid. Raises ValueError when now_iso is not an ISO date and time.
    """
    now = _parse_iso(now_iso)
    try:
        last = _parse_iso(last_iso)
        elapsed = now - last
    except (ValueError, TypeError):
        return True
    return elapsed < datetime.timedelta(0) or elapsed >= every
