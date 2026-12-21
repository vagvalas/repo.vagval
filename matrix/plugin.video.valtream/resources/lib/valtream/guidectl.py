# -*- coding: utf-8 -*-
"""Turns Kodi's TV guide on and off through a pvr.iptvsimple instance we own.

The plugin (buttons) and the service (refresh) can run at the same time, so every change to
the guide files happens under a small lock file.
"""
import json
import os
import threading
import time

import xbmc
import xbmcgui

from . import guide, kodi, xtream
from .kodi import tr

PVR_ID = "pvr.iptvsimple"
PVR_PROFILE = "special://profile/addon_data/%s/" % PVR_ID
M3U_SPECIAL = "special://profile/addon_data/%s/guide/valtv.m3u" % kodi.ADDON_ID
REFRESH_EVERY = 12 * 3600
SETTLE_SECONDS = 2  # PVR clients stop in a background job after the add-on is disabled
LOCK_STALE = 180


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


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d-%d.tmp" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp, path)


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _save_state(ctx, state):
    _write(_state_path(ctx), json.dumps(state))


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


class _Lock(object):
    def __init__(self, ctx):
        self.path = os.path.join(_guide_dir(ctx), "lock")
        self.held = False

    def acquire(self, monitor, wait_seconds=0):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        deadline = time.time() + wait_seconds
        while True:
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                self.held = True
                return True
            except OSError:
                try:
                    if time.time() - os.path.getmtime(self.path) > LOCK_STALE:
                        _remove(self.path)
                        continue
                except OSError:
                    continue
            if time.time() >= deadline or monitor.waitForAbort(0.5):
                return False

    def release(self):
        if self.held:
            _remove(self.path)
            self.held = False


def read_instances():
    folder = kodi.translate(PVR_PROFILE)
    try:
        names = os.listdir(folder)
    except OSError:
        return {}
    out = {}
    for num in guide.instance_numbers(names):
        text = _read(os.path.join(folder, "instance-settings-%d.xml" % num))
        if text is not None:
            out[num] = text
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
            break
        if monitor.waitForAbort(0.25):
            return False
    if not flag:
        monitor.waitForAbort(SETTLE_SECONDS)
    return True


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
    progress = xbmcgui.DialogProgressBG()
    progress.create(kodi.NAME, tr(32129))
    try:
        for i in range(180):
            status = pvr_status()
            if status is not None:
                return status
            progress.update(min(95, i), kodi.NAME, tr(32129))
            if monitor.waitForAbort(0.5):
                break
    finally:
        progress.close()
    kodi.ok(tr(32122))
    return None


# ---- public ----------------------------------------------------------------------------------

def guide_owner(ctx):
    """The profile whose channels are in the TV guide. A guide turned on before 1.2 belongs
    to the last used profile."""
    state = load_state(ctx)
    if not state.get("instance"):
        return None
    return state.get("profile") or ctx.profiles.last()


def owns_guide(ctx):
    return guide_owner(ctx) == ctx.member_id


def is_on(ctx):
    state = load_state(ctx)
    if not state.get("instance"):
        return False
    return guide.owned_instance(read_instances(), state.get("instance")) is not None


def _build_m3u(ctx):
    store = ctx.lists()
    return guide.build_m3u(ctx.creds, ctx.fmt, ctx.categories("live"), ctx.live(),
                           groups=store.channel_groups(), extra=store.list_channels())


def _dirty_path(ctx):
    return os.path.join(_guide_dir(ctx), "lists-changed")


def lists_changed(ctx):
    """A channel list changed: rewrite the M3U only. iptvsimple re-reads it within the hour;
    "Update TV guide now" applies it at once. When the guide files are busy, a flag tells the
    service to do it on its next round. Never fails the list action."""
    try:
        if not is_on(ctx) or not owns_guide(ctx):
            return False
        monitor = xbmc.Monitor()
        lock = _Lock(ctx)
        if not lock.acquire(monitor, wait_seconds=2):
            _write(_dirty_path(ctx), "1")
            return False
        try:
            if not is_on(ctx):  # turned off while we waited
                return False
            m3u = _build_m3u(ctx)
            _remove(_dirty_path(ctx))
            if guide.channel_count(m3u) and _read(_m3u_path(ctx)) != m3u:
                _write(_m3u_path(ctx), m3u)
                return True
        finally:
            lock.release()
    except Exception as err:  # noqa: BLE001
        ctx.log("guide list update failed: %s: %s" % (type(err).__name__, err))
    return False


def _apply(ctx, monitor, num, write_instance, m3u):
    """Write our files with iptvsimple disabled, then enable it again."""
    status = pvr_status()
    if status and status.get("enabled"):
        _set_enabled(False, monitor)
    if _read(_m3u_path(ctx)) != m3u:
        _write(_m3u_path(ctx), m3u)
    if write_instance:
        current = _read(_instance_path(num))
        xml = guide.instance_xml(M3U_SPECIAL, xtream.xmltv_url(ctx.creds), ctx.custom_ua,
                                 existing=current)
        if xml != current:
            _write(_instance_path(num), xml)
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
    lock = _Lock(ctx)
    if not lock.acquire(monitor, wait_seconds=60):
        kodi.notify(tr(32105), error=True)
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
                          "refreshed": time.time(), "channels": count,
                          "profile": ctx.member_id})
    finally:
        progress.close()
        lock.release()
    ctx.log("TV guide on: instance %d, %d channels" % (num, count))
    xbmc.executebuiltin("Container.Refresh")
    if interactive and kodi.yesno(tr(32124) % count):
        xbmc.executebuiltin("ActivateWindow(TVGuide)")
    return True


def disable(ctx):
    monitor = xbmc.Monitor()
    lock = _Lock(ctx)
    lock.acquire(monitor, wait_seconds=60)  # best effort: turning off must always work
    try:
        state = load_state(ctx)
        existing = read_instances()
        num = guide.named_instance(existing, state.get("instance"))
        if num is not None:
            status = pvr_status()
            was_enabled = bool(status and status.get("enabled"))
            if was_enabled:
                _set_enabled(False, monitor)
            _remove(_instance_path(num))
            if was_enabled and len(existing) > 1:  # other people's instances keep working
                _set_enabled(True, monitor)
        _remove(_m3u_path(ctx))
        _remove(_state_path(ctx))
        _remove(_dirty_path(ctx))
    finally:
        lock.release()
    ctx.log("TV guide off")
    xbmc.executebuiltin("Container.Refresh")
    kodi.notify(tr(32125))


def refresh(ctx, settings_changed=False, now=None, force=False):
    """Service hook: keep the M3U fresh; re-apply after a login or filter change.

    Returns True when it refreshed, False when there was nothing to do, and None when the
    guide files were busy (the caller should try again later). Provider errors propagate.
    """
    now = time.time() if now is None else now
    state = load_state(ctx)
    owner = guide_owner(ctx)
    if owner and owner != ctx.member_id:
        ctx.use(owner)  # the guide shows its own profile's channels
    if not state.get("instance") or not ctx.creds.complete():
        return False
    age = now - float(state.get("refreshed") or 0)
    due = force or age > REFRESH_EVERY or age < 0  # age < 0: the clock was wrong last time
    new_login = state.get("fingerprint") != ctx.fingerprint()
    lists_dirty = os.path.exists(_dirty_path(ctx))
    if not (settings_changed or due or new_login or lists_dirty):
        return False
    monitor = xbmc.Monitor()
    lock = _Lock(ctx)
    if not lock.acquire(monitor):
        return None
    try:
        state = load_state(ctx)  # re-read: the guide may have been turned off meanwhile
        num = guide.owned_instance(read_instances(), state.get("instance"))
        if num is None:
            return False  # turned off, or the user removed our instance in Kodi
        if due:
            ctx.cache.put("live:all", None)
        m3u = _build_m3u(ctx)
        _remove(_dirty_path(ctx))
        if not guide.channel_count(m3u):
            return False
        m3u_changed = _read(_m3u_path(ctx)) != m3u
        if new_login or (settings_changed and m3u_changed):
            _apply(ctx, monitor, num, new_login, m3u)
        elif m3u_changed:
            _write(_m3u_path(ctx), m3u)  # iptvsimple re-reads it within the hour
        state.update({"fingerprint": ctx.fingerprint(), "refreshed": now,
                      "channels": guide.channel_count(m3u), "profile": ctx.member_id})
        _save_state(ctx, state)
    finally:
        lock.release()
    ctx.log("TV guide refreshed: %d channels" % state["channels"])
    return True
