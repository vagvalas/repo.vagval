"""Shared test builders. Later tasks add more here."""

import zipfile
from typing import Dict


def write_zip(path, members: Dict[str, bytes]) -> str:
    """Write a zip at path holding members (name -> bytes) as given, unsafe names included; returns the path.

    A name ending in "/" becomes a directory entry.
    """
    path = str(path)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return path
