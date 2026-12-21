"""Kodi's addon database (userdata/Database/Addons<N>.db): registering copied-in addons as installed and enabled.

At start-up Kodi registers an addon it finds on disk without a row in the installed table as disabled, with no
origin, and falls back to its default skin when the configured skin is disabled. Writing the rows before Kodi
restarts makes the build's addons, its skin included, start enabled and keep receiving updates from their
repository. The database is opened with sqlite3 at its real path. Pure Python, no Kodi imports.
"""

import os
import re
import sqlite3
from contextlib import closing
from typing import Dict, List, Optional

from .fs import FS

_ADDONS_DB = re.compile(r"Addons(\d+)\.db\Z", re.IGNORECASE)


def find_addons_db(fs: FS, database_dir: str) -> Optional[str]:
    """The path of the Addons<N>.db with the highest N in database_dir (the one this Kodi uses), or None."""
    newest = None  # type: Optional[tuple]
    for name in fs.listdir(database_dir)[1]:
        match = _ADDONS_DB.match(name)
        if match and (newest is None or int(match.group(1)) > newest[0]):
            newest = (int(match.group(1)), name)
    return None if newest is None else os.path.join(database_dir, newest[1])


def mark_installed(db_path: str, addon_ids: List[str], origins: Dict[str, str], now: str) -> None:
    """Make each addon an installed, enabled addon of the database at db_path, in one transaction.

    A new row gets installDate now and no origin; an existing row keeps its installDate. Every listed row is enabled
    and loses its disabled reason. An addon with a non-empty entry in origins gets that origin (its repository).
    Raises sqlite3.Error, with nothing written, when the database is missing (it is never created), locked for longer
    than 10 seconds or unusable.
    """
    if not os.path.isfile(db_path):  # sqlite3 would quietly create an empty database
        raise sqlite3.OperationalError("no Addons database at %s" % db_path)
    with closing(sqlite3.connect(db_path, timeout=10)) as conn:
        for addon in addon_ids:
            conn.execute(
                "INSERT OR IGNORE INTO installed(addonID, enabled, installDate, origin, disabledReason) "
                "VALUES(?,1,?,'',0)",
                (addon, now),
            )
            conn.execute("UPDATE installed SET enabled=1, disabledReason=0 WHERE addonID=?", (addon,))
            origin = origins.get(addon)
            if origin:
                conn.execute("UPDATE installed SET origin=? WHERE addonID=?", (origin, addon))
        conn.commit()  # an error before this point closes the connection uncommitted: nothing is written
