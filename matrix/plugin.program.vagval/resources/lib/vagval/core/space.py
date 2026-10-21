"""Free-space checks before an install: how much room it needs, and whether the device has it.

Two checks: before the download, from the catalog entry (install_need), and once the zip is downloaded, from what
it really unpacks to (unpack_need). The build maker writes the catalog entry's min_free_mb (catalog_min_free_mb) so
the first check already knows the unpacked size.

Pure Python, no Kodi imports; the zip is a real path (zipfile).
"""

import zipfile
from typing import Optional

_MB = 1024 * 1024
CATALOG_MARGIN_MB = 50  # on top of what catalog_min_free_mb counts: Kodi and the wizard write files of their own

# The downloaded zip, its unpacked copy in staging and the files copied into the Kodi folder all exist at the
# same time, and unpacked files are bigger than the zip they came from.
_INSTALL_FACTOR = 4


def install_need(size: int, min_free_mb: Optional[int]) -> int:
    """Bytes of free space an install needs, for a build zip of `size` bytes.

    Four times the download, or the catalog entry's own minimum (min_free_mb, in MB) when that is larger.
    """
    return max(_INSTALL_FACTOR * size, (min_free_mb or 0) * _MB)


def unpacked_size(zip_path: str) -> Optional[int]:
    """Bytes the zip's members unpack to (the sum of ZipInfo.file_size); None when it cannot be read as a zip (the
    package check says what is wrong with it)."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            return sum(info.file_size for info in zf.infolist())
    except Exception:  # BadZipFile, a missing file, and whatever else zipfile raises for a damaged one
        return None


def unpack_need(unpacked: int) -> int:
    """Bytes of free space an install needs once its zip is downloaded (the zip itself is already on disk): the
    unpacked copy in staging, and the copy of it in the Kodi folder."""
    return 2 * unpacked


def catalog_min_free_mb(zip_size: int, unpacked: int) -> int:
    """The min_free_mb the build maker writes into a catalog entry: the download, the staging copy and the copy in
    the Kodi folder, in whole MB, plus CATALOG_MARGIN_MB."""
    return -(-(zip_size + 2 * unpacked) // _MB) + CATALOG_MARGIN_MB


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
