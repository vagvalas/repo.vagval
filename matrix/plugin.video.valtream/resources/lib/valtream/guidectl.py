# -*- coding: utf-8 -*-
"""Turns Kodi's TV guide on and off through a pvr.iptvsimple instance we own."""
import json
import os
import time

import xbmc
import xbmcgui

from . import guide, kodi, xtream
from .kodi import tr

PVR_ID = "pvr.iptvsimple"
PVR_PROFILE = "special://profile/addon_data/%s/" % PVR_ID
M3U_SPECIAL = "special://profile/addon_data/%s/guide/valtv.m3u" % kodi.ADDON_ID
REFRESH_EVERY = 12 * 3600


# ---- small file helpers --------------------------------------------------------------------

def _guide_dir(ctx):
    return os.path.join(ctx.profile, "guide")


def _state_path(ctx):
    return os.path.join(_guide_dir(ctx), "state.json")


def _m3u_path(ctx):
    return os.path.join(_guide_dir(ctx), "valtv.m3u")


def load_state(ctx):
    try:
        with open(_state_path(ctx), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(ctx, state):
    os.makedirs(_guide_dir(ctx), exist_ok=True)
    with open(_state_path(ctx), "w", encoding="utf-8") as f:
        json.dump(state, f)


def _write_if_changed(path, content):
    try:
        with open(path, "r", encoding="utf-8") as f:
            if f.read() == content:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp, path)
    return True


def read_instances():
    folder = kodi.translate(PVR_PROFILE)
    try:
        names = os.listdir(folder)
    except OSError:
        return {}
    out = {}
    for num in guide.instance_numbers(names):
        try:
            with open(os.path.join(folder, "instance-settings-%d.xml" % num), "r",
                      encoding="utf-8") as f:
                out[num] = f.read()
        except OSError:
            continue
    return out


def _instance_path(num):
    return os.path.join(kodi.translate(PVR_PROFILE), "instance-settings-%d.xml" % num)


# ---- iptvsimple control -------------------------------------------------------------------

def pvr_status():
    """None if not installed, else {'enabled': bool, 'version': str}."""
    r = kodi.jsonrpc("Addons.GetAddonDetails",
                     {"addonid": PVR_ID, "properties": ["enabled", "version"]})
    addon = (r.get("result") or {}).get("addon") if "error" not in r else None
    return addon or None


def _set_enabled(flag, monitor):
    kodi.jsonrpc("Addons.SetAddonEnabled", {"addonid": PVR_ID, "enabled": flag})
    for _ in range(40):
        status = pvr_status()
        if status and bool(status.get("enabled")) == flag:
            return True
        if monitor.waitForAbort(0.25):
            return False
    return False


def kodi_major():
    try:
        return int(xbmc.getInfoLabel("System.BuildVersion").split(".")[0])
    except (ValueError, IndexError):
        return 0


def _ensure_pvr(interactive, monitor):
    status = pvr_status()
    if status is not None or not interactive:
        return status
    if not kodi.yesno(tr(32121)):
        return None
    xbmc.executebuiltin("InstallAddon(%s)" % PVR_ID, True)
    for _ in range(240):
        status = pvr_status()
        if status is not None:
            return status
        if monitor.waitForAbort(0.5):
            break
    kodi.ok(tr(32122))
    return None


# ---- public ----------------------------------------------------------------------------------

def is_on(ctx):
    state = load_state(ctx)
    if not state.get("instance"):
        return False
    return guide.owned_instance(read_instances(), state.get("instance")) is not None


def _build_m3u(ctx):
    cats = ctx.categories("live")
    streams = ctx.live()
    return guide.build_m3u(ctx.creds, ctx.fmt, cats, streams)


def _apply(ctx, monitor, num, write_instance, m3u):
    """Write our files with iptvsimple disabled, then enable it again."""
    status = pvr_status()
    was_enabled = bool(status and status.get("enabled"))
    if was_enabled:
        _set_enabled(False, monitor)
    _write_if_changed(_m3u_path(ctx), m3u)
    if write_instance:
        xml = guide.instance_xml(M3U_SPECIAL, xtream.xmltv_url(ctx.creds), ctx.custom_ua)
        _write_if_changed(_instance_path(num), xml)
    _set_enabled(True, monitor)


def enable(ctx, interactive=True):
    """Turn on (or re-apply) the guide. Returns True when it is on."""
    monitor = xbmc.Monitor()
    if not ctx.has_creds():
        kodi.ok(tr(32126))
        return False
    if kodi_major() and kodi_major() < 20:
        kodi.ok(tr(32120))
        return False
    ctx.check_creds()
    if _ensure_pvr(interactive, monitor) is None:
        return False
    progress = xbmcgui.DialogProgressBG()
    progress.create(kodi.NAME, tr(32123))
    try:
        ctx.client.login()
        ctx.cache.put("live:all", None)  # force a fresh channel list
        m3u = _build_m3u(ctx)
        count = guide.channel_count(m3u)
        if not count:
            kodi.ok(tr(32127))
            return False
        state = load_state(ctx)
        num = guide.pick_instance(read_instances(), state.get("instance"))
        progress.update(60, kodi.NAME, tr(32128))
        _apply(ctx, monitor, num, True, m3u)
        _save_state(ctx, {"instance": num, "fingerprint": ctx.fingerprint(),
                          "refreshed": time.time(), "channels": count})
    finally:
        progress.close()
    ctx.log("TV guide on: instance %d, %d channels" % (num, count))
    if interactive and kodi.yesno(tr(32124) % count):
        xbmc.executebuiltin("ActivateWindow(TVGuide)")
    return True


def disable(ctx):
    monitor = xbmc.Monitor()
    state = load_state(ctx)
    existing = read_instances()
    num = guide.owned_instance(existing, state.get("instance"))
    if num is not None:
        status = pvr_status()
        if status and status.get("enabled"):
            _set_enabled(False, monitor)
        try:
            os.remove(_instance_path(num))
        except OSError:
            pass
        if len(existing) > 1:  # other people's instances keep working
            _set_enabled(True, monitor)
    for path in (_m3u_path(ctx), _state_path(ctx)):
        try:
            os.remove(path)
        except OSError:
            pass
    ctx.log("TV guide off")
    kodi.notify(tr(32125))


def refresh(ctx, settings_changed=False, now=None):
    """Service hook: keep the M3U fresh; re-apply after a login or filter change."""
    now = time.time() if now is None else now
    state = load_state(ctx)
    if not state.get("instance") or not ctx.creds.complete():
        return False
    num = guide.owned_instance(read_instances(), state.get("instance"))
    if num is None:
        return False  # the user removed our instance in Kodi: leave it alone
    due = now - float(state.get("refreshed") or 0) > REFRESH_EVERY
    if not (settings_changed or due):
        return False
    monitor = xbmc.Monitor()
    if due:
        ctx.cache.put("live:all", None)
    m3u = _build_m3u(ctx)
    if not guide.channel_count(m3u):
        return False
    new_login = state.get("fingerprint") != ctx.fingerprint()
    try:
        with open(_m3u_path(ctx), "r", encoding="utf-8") as f:
            m3u_changed = f.read() != m3u
    except OSError:
        m3u_changed = True
    if new_login or (settings_changed and m3u_changed):
        _apply(ctx, monitor, num, new_login, m3u)
    elif m3u_changed:
        _write_if_changed(_m3u_path(ctx), m3u)  # iptvsimple re-reads it within the hour
    state.update({"fingerprint": ctx.fingerprint(), "refreshed": now,
                  "channels": guide.channel_count(m3u)})
    _save_state(ctx, state)
    ctx.log("TV guide refreshed: %d channels" % state["channels"])
    return True
