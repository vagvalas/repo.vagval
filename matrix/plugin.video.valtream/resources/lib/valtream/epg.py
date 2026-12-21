# -*- coding: utf-8 -*-
"""EPG listings from get_short_epg / get_simple_data_table. Pure Python."""
import base64
import binascii
import time


def _b64(text):
    if not text:
        return ""
    try:
        return base64.b64decode(text, validate=True).decode("utf-8").strip()
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return str(text).strip()


def _int(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def decode_listing(raw):
    archive = raw.get("has_archive")
    return {
        "title": _b64(raw.get("title")),
        "desc": _b64(raw.get("description")),
        "start": _int(raw.get("start_timestamp")),
        "end": _int(raw.get("stop_timestamp") or raw.get("end_timestamp")),
        "start_local": str(raw.get("start") or ""),
        # Panels that leave has_archive out of the table still serve the archive.
        "has_archive": True if archive is None else _int(archive) == 1,
    }


def minutes(listing):
    return max(1, int(round((listing["end"] - listing["start"]) / 60.0)))


def _decoded(listings):
    out = [l if "start_local" in l else decode_listing(l) for l in listings]
    return sorted((l for l in out if l["start"] and l["end"] > l["start"]),
                  key=lambda l: l["start"])


def now_next(listings, now=None):
    now = time.time() if now is None else now
    cur = nxt = None
    for l in _decoded(listings):
        if l["start"] <= now < l["end"]:
            cur = l
        elif l["start"] >= now and nxt is None:
            nxt = l
    return cur, nxt


def catchup_days(listings, now=None, archive_days=7, to_local=time.localtime):
    """Past, archived programmes inside the archive window.

    Returns [(YYYY-MM-DD, [programme, ...])], newest day first, latest programme first.
    """
    now = time.time() if now is None else now
    oldest = now - max(1, archive_days) * 86400
    days = {}
    for l in _decoded(listings):
        if not l["has_archive"] or l["end"] > now or l["start"] < oldest:
            continue
        if not l["start_local"]:
            continue
        key = time.strftime("%Y-%m-%d", to_local(l["start"]))
        days.setdefault(key, []).append(l)
    return [(k, sorted(days[k], key=lambda l: l["start"], reverse=True))
            for k in sorted(days, reverse=True)]
