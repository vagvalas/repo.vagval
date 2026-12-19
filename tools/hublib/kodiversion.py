"""Kodi addon version ordering (Debian-style, as used by Kodi's AddonVersion)."""
from typing import Optional, Tuple


def _digit(c: str) -> bool:
    # Only ASCII 0-9: str.isdigit() also accepts "²" (which int() rejects) and other
    # scripts' digits (which int() reads as numbers).
    return "0" <= c <= "9"


def _order(c: str) -> int:
    # '~' sorts below end-of-string; letters below other characters.
    if c == "~":
        return -1
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def _cmp_part(a: str, b: str) -> int:
    """Compare two strings with the Debian algorithm (no epoch handling)."""
    i = j = 0
    while i < len(a) or j < len(b):
        # non-digit run
        while (i < len(a) and not _digit(a[i])) or (j < len(b) and not _digit(b[j])):
            ca = _order(a[i]) if i < len(a) and not _digit(a[i]) else 0
            cb = _order(b[j]) if j < len(b) and not _digit(b[j]) else 0
            if ca != cb:
                return -1 if ca < cb else 1
            if i < len(a) and not _digit(a[i]):
                i += 1
            if j < len(b) and not _digit(b[j]):
                j += 1
        # digit run
        si = i
        while i < len(a) and _digit(a[i]):
            i += 1
        sj = j
        while j < len(b) and _digit(b[j]):
            j += 1
        na = int(a[si:i] or "0")
        nb = int(b[sj:j] or "0")
        if na != nb:
            return -1 if na < nb else 1
    return 0


def _strip_epoch(v: str) -> str:
    head, sep, rest = v.partition(":")
    return rest if sep and head and all(_digit(c) for c in head) else v


def compare(a: str, b: str) -> int:
    """Return -1, 0 or 1 as Kodi would order version a against b."""
    return _cmp_part(_strip_epoch(a), _strip_epoch(b))


def at_least(have: str, need: Optional[str]) -> bool:
    return need is None or compare(have, need) >= 0


def in_range(v: str, lo: Optional[str], hi: Optional[str]) -> bool:
    return (lo is None or compare(v, lo) >= 0) and (hi is None or compare(v, hi) <= 0)


def overlap(lo1: Optional[str], hi1: Optional[str],
            lo2: Optional[str], hi2: Optional[str]) -> Optional[Tuple[Optional[str], Optional[str]]]:
    """Intersection of two inclusive ranges (None = unbounded); None if empty."""
    lo = lo1 if lo2 is None or (lo1 is not None and compare(lo1, lo2) >= 0) else lo2
    hi = hi1 if hi2 is None or (hi1 is not None and compare(hi1, hi2) <= 0) else hi2
    if lo is not None and hi is not None and compare(lo, hi) > 0:
        return None
    return (lo, hi)
