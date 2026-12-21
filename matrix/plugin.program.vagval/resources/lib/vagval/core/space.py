"""Free-space check before a change: whether the device has room for the automatic backup on top of it.

Pure Python, no Kodi imports.
"""

_MB = 1024 * 1024


def check_space(free: int, install: int, backup: int) -> str:
    """Compare free bytes with what the install needs and with what the automatic backup before it needs (0 when none).

    "ok": both fit. "no_backup_room": the install fits but the backup on top of it does not, so the caller asks
    before going on without a backup. "insufficient": the install itself does not fit.
    """
    if free < install:
        return "insufficient"
    if free < install + backup:
        return "no_backup_room"
    return "ok"
