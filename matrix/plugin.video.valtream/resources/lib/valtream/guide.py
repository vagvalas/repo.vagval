# -*- coding: utf-8 -*-
"""Files for Kodi's TV guide through pvr.iptvsimple. Pure Python.

- build_m3u(): the channel list iptvsimple reads (after our category filter).
- instance_xml(): an iptvsimple instance-settings-N.xml (Kodi 20+ PVR instances).
- pick_instance(): which instance number is ours.
"""
import re
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

from . import xtream

INSTANCE_NAME = "Val TV"
INSTANCE_FILE = re.compile(r"^instance-settings-(\d+)\.xml$")


def _attr(value, group=False):
    value = re.sub(r"[\r\n\t]+", " ", str(value or "")).replace('"', "'").strip()
    if group:
        value = value.replace(";", ",")  # iptvsimple splits group-title on ';'
    return value


def build_m3u(creds, fmt, cats, streams, groups=None, extra=()):
    """The channel list iptvsimple reads.

    cats: the visible categories, in display order. streams: live streams (any order).
    groups: {stream_id: [list names]}, the user's lists, which become extra TV-guide groups.
    extra: channels from the user's lists, kept even when the filter hides their category
           (as long as the provider still lists them). A hidden category's name never shows.
    """
    groups = groups or {}
    order = dict((c["id"], i) for i, c in enumerate(cats))
    names = dict((c["id"], c["name"]) for c in cats)
    keep = [s for s in streams if s.get("category_id") in order]
    keep.sort(key=lambda s: order[s["category_id"]])  # stable: keeps provider order inside
    have = set(s["id"] for s in keep)
    fresh = dict((s["id"], s) for s in streams)
    for snap in extra:  # only channels the provider still has
        if snap.get("id") in fresh and snap["id"] not in have:
            keep.append(fresh[snap["id"]])
            have.add(snap["id"])
    lines = ["#EXTM3U"]
    for s in keep:
        group_names = [names.get(s.get("category_id"), "")] + list(groups.get(s["id"], []))
        seen, clean = set(), []
        for n in (_attr(n, group=True) for n in group_names):
            if n and n.casefold() not in seen:
                seen.add(n.casefold())
                clean.append(n)
        attrs = [("tvg-id", _attr(s.get("epg_id"))), ("tvg-name", _attr(s["name"])),
                 ("tvg-logo", _attr(s.get("icon"))), ("group-title", ";".join(clean))]
        if s.get("archive"):
            attrs += [("catchup", "xc"), ("catchup-days", str(s.get("archive_days") or 1))]
        attr_text = " ".join('%s="%s"' % (k, v) for k, v in attrs if v)
        lines.append("#EXTINF:-1 %s,%s" % (attr_text, _attr(s["name"])))
        lines.append(xtream.live_url(creds, s["id"], fmt))
    return "\n".join(lines) + "\n"


def channel_count(m3u_text):
    return sum(1 for line in m3u_text.splitlines() if line.startswith("#EXTINF"))


def instance_values(m3u_path, epg_url, user_agent="", name=INSTANCE_NAME):
    """The iptvsimple settings Val TV owns, in file order."""
    values = [
        ("kodi_addon_instance_name", name),
        ("kodi_addon_instance_enabled", "true"),
        ("m3uPathType", "0"),
        ("m3uPath", m3u_path),
        ("m3uCache", "false"),
        ("m3uRefreshMode", "1"),
        ("m3uRefreshIntervalMins", "60"),
        ("epgPathType", "1"),
        ("epgUrl", epg_url),
        ("epgCache", "true"),
        ("catchupEnabled", "true"),
        ("defaultUserAgent", user_agent or ""),
    ]
    return values


def instance_xml(m3u_path, epg_url, user_agent="", name=INSTANCE_NAME, existing=None):
    """A complete instance-settings file.

    With ``existing`` (the current file of our instance), every setting we do not own is kept,
    so tweaks made in iptvsimple's own dialog (time shift, catch-up correction...) survive.
    """
    ours = instance_values(m3u_path, epg_url, user_agent, name)
    keys = set(k for k, _v in ours)
    kept = []
    if existing:
        try:
            root = ElementTree.fromstring(existing)
        except (ElementTree.ParseError, TypeError, ValueError):
            root = None
        if root is not None:
            for el in root.iter("setting"):
                if el.get("id") and el.get("id") not in keys:
                    attrs = "".join(' %s=%s' % (k, quoteattr(v)) for k, v in sorted(el.attrib.items())
                                    if k != "id")
                    kept.append('    <setting id=%s%s>%s</setting>' % (
                        quoteattr(el.get("id")), attrs, escape(el.text or "")))
    rows = ['    <setting id="%s">%s</setting>' % (k, escape(v)) for k, v in ours
            if v or k != "defaultUserAgent"]
    return '<settings version="2">\n%s\n</settings>\n' % "\n".join(rows + kept)


def _values(xml_text):
    try:
        root = ElementTree.fromstring(xml_text)
    except (ElementTree.ParseError, TypeError, ValueError):
        return None
    return dict((s.get("id"), (s.text or "").strip()) for s in root.iter("setting"))


def instance_name_of(xml_text):
    values = _values(xml_text)
    if values is None or "kodi_addon_instance_name" not in values:
        return None
    return values["kodi_addon_instance_name"]


def instance_numbers(filenames):
    out = []
    for name in filenames:
        m = INSTANCE_FILE.match(name)
        if m:
            out.append(int(m.group(1)))
    return sorted(out)


def is_blank(xml_text):
    """An instance Kodi made by itself and nobody configured (no playlist of any kind)."""
    values = _values(xml_text)
    if values is None:
        return False
    return not any(values.get(k) for k in ("m3uPath", "m3uUrl", "xtreamServer"))


def pick_instance(existing, recorded=None, name=INSTANCE_NAME):
    """existing: {number: xml_text}. Reuse ours, then a blank one Kodi made, else a new number."""
    if recorded in existing and instance_name_of(existing[recorded]) == name:
        return recorded
    for num in sorted(existing):
        if instance_name_of(existing[num]) == name:
            return num
    for num in sorted(existing):
        if is_blank(existing[num]):
            return num
    return (max(existing) + 1) if existing else 1


def owned_instance(existing, recorded=None, name=INSTANCE_NAME):
    """Our instance number if its file is still ours, else None."""
    if recorded in existing and instance_name_of(existing[recorded]) == name:
        return recorded
    return None


def named_instance(existing, recorded=None, name=INSTANCE_NAME):
    """Like owned_instance, but also finds our instance when our state file is gone."""
    num = owned_instance(existing, recorded, name)
    if num is not None:
        return num
    for num in sorted(existing):
        if instance_name_of(existing[num]) == name:
            return num
    return None
