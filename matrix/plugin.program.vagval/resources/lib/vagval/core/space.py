"""Free-space checks before an install: how much room it needs, and whether the device has it.

Pure Python, no Kodi imports.
"""

from typing import Optional

_MB = 1024 * 1024

# The downloaded zip, its unpacked copy in staging and the files copied into the Kodi folder all exist at the
# same time, and unpacked files are bigger than the zip they came from.
_INSTALL_FACTOR = 4


def install_need(size: int, min_free_mb: Optional[int]) -> int:
    """Bytes of free space an install needs, for a build zip of `size` bytes.

    Four times the download, or the catalog entry's own minimum (min_free_mb, in MB) when that is larger.
    """
    return max(_INSTALL_FACTOR * size, (min_free_mb or 0) * _MB)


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
