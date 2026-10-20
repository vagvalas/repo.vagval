"""Version parsing and comparison. Pure Python, no Kodi imports."""

import re
from typing import Tuple

_NUMERIC = re.compile(r"[0-9]+")


def parse_version(text: str) -> Tuple[int, ...]:
    """Parse "21.3.0-Omega" or "3.0.0~beta7" into a tuple of ints.

    Everything from the first '-', '~' or '+' is ignored; non-numeric parts become 0.
    """
    core = re.split(r"[-~+]", text.strip(), maxsplit=1)[0]
    return tuple(int(p) if _NUMERIC.fullmatch(p) else 0 for p in core.split("."))


def _padded(a: Tuple[int, ...], b: Tuple[int, ...]) -> Tuple[Tuple[int, ...], Tuple[int, ...]]:
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)), b + (0,) * (width - len(b))


def compare_versions(a: str, b: str) -> int:
    """Return -1, 0 or 1 as a is older than, equal to or newer than b ("1.6" == "1.6.0")."""
    pa, pb = _padded(parse_version(a), parse_version(b))
    return (pa > pb) - (pa < pb)


def is_newer(a: str, b: str) -> bool:
    return compare_versions(a, b) > 0


def in_range(v: str, vmin: str, vmax: str) -> bool:
    """True when vmin <= v <= vmax."""
    return compare_versions(vmin, v) <= 0 <= compare_versions(vmax, v)


def kodi_range_for_major(major: int) -> Tuple[str, str]:
    """Internal xbmc.addon version range (inclusive) of a Kodi major release.

    Kodi 22 pre-releases already report 21.90+, so its range starts at 21.90.0.
    """
    low = "%d.90.0" % (major - 1) if major >= 22 else "%d.0.0" % major
    return low, "%d.89.99" % major


def kodi_major(version: str) -> int:
    """Kodi major release for an internal xbmc.addon version ("21.90.901" -> 22)."""
    parts = _padded(parse_version(version), (0, 0))[0]
    return parts[0] + 1 if parts[1] >= 90 else parts[0]
