# -*- coding: utf-8 -*-
"""Thin Kodi glue: settings, data access with cache, list rendering, dialogs, logging."""
import hashlib
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import parse_qsl, quote, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from . import catalog, views, xtream
from .cache import FileCache
from .mylists import ListStore
from .profiles import ProfileStore

ADDON_ID = "plugin.video.valtream"
NAME = "Val TV"

TTL_LISTS = 6 * 3600
TTL_INFO = 24 * 3600
TTL_EPG = 15 * 60
NOW_PLAYING_MAX = 150
NOW_PLAYING_WORKERS = 6
NOW_PLAYING_TIMEOUT = 4
NOW_PLAYING_DEADLINE = 8

ERRORS = {"auth": 32100, "expired": 32101, "network": 32102, "bad_response": 32103,
          "bad_server": 32104}


def addon():
    return xbmcaddon.Addon(ADDON_ID)


def tr(sid):
    return addon().getLocalizedString(sid)


def log(msg, level=None, creds=None):
    xbmc.log("[%s] %s" % (ADDON_ID, xtream.redact(msg, creds)),
             xbmc.LOGINFO if level is None else level)


def translate(path):
    return xbmcvfs.translatePath(path)


# ---- dialogs --------------------------------------------------------------------------------

def notify(msg, error=False, ms=4000):
    icon = xbmcgui.NOTIFICATION_ERROR if error else xbmcgui.NOTIFICATION_INFO
    xbmcgui.Dialog().notification(NAME, msg, icon, ms)


def ok(msg):
    xbmcgui.Dialog().ok(NAME, msg)


def yesno(msg):
    return bool(xbmcgui.Dialog().yesno(NAME, msg))


def text(heading, body):
    xbmcgui.Dialog().textviewer(heading, body)


def select(heading, options):
    return xbmcgui.Dialog().select(heading, options)


def keyboard(heading, default="", hidden=False, allow_empty=False):
    """The typed text; None when cancelled (or empty, unless allow_empty)."""
    kb = xbmc.Keyboard(default, heading, hidden)
    kb.doModal()
    if not kb.isConfirmed():
        return None
    text = kb.getText().strip()
    return text if (text or allow_empty) else None


def error_text(err):
    sid = ERRORS.get(getattr(err, "kind", ""), 32102)
    msg = tr(sid)
    if "%s" in msg:
        msg = msg % str(err).split(": ", 1)[-1]
    return msg


# ---- context: settings + data -----------------------------------------------------------------

HOME = 10000


def _prop(name):
    """Home-window properties live as long as Kodi runs; the data-folder hash keeps two Kodi
    user profiles (two addon_data folders) apart."""
    folder = translate(addon().getAddonInfo("profile"))
    return "valtream.%s.%s" % (hashlib.sha1(folder.encode("utf-8")).hexdigest()[:8], name)
OLD_SETTINGS = ("server", "username", "password", "stream_format", "category_filter",
                "hide_adult")


def _home():
    return xbmcgui.Window(HOME)


def active_member_id():
    return _home().getProperty(_prop("profile")) or None


def set_active_member(pid):
    if pid:
        _home().setProperty(_prop("profile"), pid)
    else:
        _home().clearProperty(_prop("profile"))


def is_unlocked(pid):
    return ("," + pid + ",") in (_home().getProperty(_prop("unlocked")) or ",")


def mark_unlocked(pid):
    if not is_unlocked(pid):
        current = _home().getProperty(_prop("unlocked")) or ","
        _home().setProperty(_prop("unlocked"), current + pid + ",")


def forget_unlocked(pid=None):
    """Lock one profile again, or all of them."""
    if pid is None:
        _home().clearProperty(_prop("unlocked"))
        return
    current = _home().getProperty(_prop("unlocked")) or ","
    _home().setProperty(_prop("unlocked"), current.replace("," + pid + ",", ","))


def coming_from_outside():
    """True when Val TV is being opened (from Home, Add-ons...), not navigated inside."""
    return not xbmc.getInfoLabel("Container.FolderPath").startswith("plugin://%s/" % ADDON_ID)


def ask_pin(heading):
    """A hidden 4-digit entry. Returns the digits, or None when cancelled."""
    value = xbmcgui.Dialog().numeric(0, heading, "", True)
    return value or None


class Context(object):
    """Settings, the active family profile and its data. ``member_id`` overrides the profile
    chosen in this Kodi session (the service uses the TV guide's profile)."""

    def __init__(self, fetch=None, member_id=None):
        a = addon()
        get = a.getSetting
        self.addon = a
        self._fetch = fetch
        self.profile = translate(a.getAddonInfo("profile"))  # the add-on's data folder
        self.profiles = ProfileStore(os.path.join(self.profile, "profiles.json"))
        self._migrate(a)
        self.show_now = get("now_playing") != "false"
        self.custom_ua = get("user_agent").strip()
        try:
            self.timeout = max(5, int(get("timeout") or 20))
        except ValueError:
            self.timeout = 20
        self.use(member_id if member_id is not None else active_member_id())

    def use(self, member_id):
        """Switch this context to a profile (or to none)."""
        self.member = self.profiles.get(member_id) if member_id else None
        m = self.member or {}
        self.bad_server = False
        try:
            self.creds = xtream.Credentials(m.get("server", ""), m.get("username", ""),
                                            m.get("password", ""))
        except xtream.XtreamError:
            self.bad_server = True
            self.creds = xtream.Credentials("", m.get("username", ""), m.get("password", ""))
        self.fmt = m.get("fmt") or "ts"
        self.words = catalog.parse_filter(m.get("filter", ""))
        self.hide_adult = m.get("hide_adult", True) is not False
        ua = self.custom_ua or xbmc.getUserAgent()
        self.client = xtream.XtreamClient(self.creds, self._fetch, user_agent=ua,
                                          timeout=self.timeout)
        self.cache = FileCache(os.path.join(self.profile, "cache", self.creds.account_key()))

    @property
    def member_id(self):
        return self.member["id"] if self.member else None

    def member_dir(self, member_id=None):
        return os.path.join(self.profile, "profiles", member_id or self.member_id or "none")

    def views_path(self):
        return os.path.join(self.member_dir(), "views.json")

    def _migrate(self, a):
        """1.1.x kept one login in the settings: it becomes the first profile, with its lists,
        views and TV guide. Safe to repeat after a crash, and only one Kodi process does it
        (widgets and the service may start together)."""
        old = dict((k, a.getSetting(k)) for k in OLD_SETTINGS)
        if not (old["server"] or old["username"] or old["password"]):
            return
        lock = os.path.join(self.profile, "migrate.lock")
        monitor = xbmc.Monitor()
        for _ in range(30):
            try:
                os.makedirs(self.profile, exist_ok=True)
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                break
            except OSError:
                try:
                    if time.time() - os.path.getmtime(lock) > 60:
                        os.remove(lock)
                        continue
                except OSError:
                    continue
                if monitor.waitForAbort(0.1):
                    return
        else:
            return  # another process is migrating; it clears the settings when done
        try:
            if os.path.exists(self.profiles.path):  # done before (or by the other process)
                self._clear_old(a)
                return
            try:
                creds = xtream.Credentials(old["server"], old["username"], old["password"])
            except xtream.XtreamError:
                return
            if not creds.complete():
                return
            pid = "1"  # no profiles.json yet: a profiles/1 folder can only be ours from a crash
            folder = self.member_dir(pid)
            os.makedirs(folder, exist_ok=True)
            moves = [(os.path.join(self.profile, "lists", creds.account_key() + ".json"),
                      "lists.json"), (os.path.join(self.profile, "views.json"), "views.json")]
            for src, name in moves:  # files first: a crash before the profile exists repeats
                dst = os.path.join(folder, name)
                if os.path.exists(src) and not os.path.exists(dst):
                    os.replace(src, dst)
            state_path = os.path.join(self.profile, "guide", "state.json")
            if os.path.exists(state_path):
                with open(state_path, "r", encoding="utf-8") as f:
                    state = json.load(f)
                if isinstance(state, dict) and not state.get("profile"):
                    state["profile"] = pid
                    with open(state_path, "w", encoding="utf-8") as f:
                        json.dump(state, f)
            made = self.profiles.migrate(old, tr(32301), pid=pid)
            if made:
                log("the old login is now profile %s" % made)
                self._clear_old(a)
        except (OSError, ValueError) as err:
            log("moving the 1.1 login to a profile failed: %s" % type(err).__name__)
        finally:
            try:
                os.remove(lock)
            except OSError:
                pass

    @staticmethod
    def _clear_old(a):
        for k in ("server", "username", "password", "category_filter"):
            if a.getSetting(k):
                a.setSetting(k, "")

    def has_creds(self):
        return self.member is not None and (self.creds.complete() or self.bad_server)

    def check_creds(self):
        if self.bad_server:
            raise xtream.XtreamError("Bad server address", "bad_server")

    def log(self, msg, level=None):
        log(msg, level, self.creds)

    def cached(self, key, ttl, fn):
        value = self.cache.get(key, ttl)
        if value is None:
            self.check_creds()
            value = fn()
            if value:  # never keep an empty answer: it may be a lapsed or mistyped login
                self.cache.put(key, value)
        return value

    def lists(self):
        return ListStore(os.path.join(self.member_dir(), "lists.json"), default_name=tr(32203))

    def find_item(self, kind, item_id, category_id=None):
        """A channel, movie or series as listed by the provider (for list snapshots)."""
        fetch = {"live": self.live, "vod": self.vod, "series": self.series}[kind]
        for source in ([fetch(category_id)] if category_id else []) + [None]:
            items = fetch() if source is None else source
            for i in items:
                if i["id"] == item_id:
                    return i
        return None

    def clear_cache(self):
        shutil.rmtree(os.path.join(self.profile, "cache"), ignore_errors=True)

    # lists
    def live_categories(self):
        return self.cached("live_cats", TTL_LISTS, self.client.live_categories)

    def vod_categories(self):
        return self.cached("vod_cats", TTL_LISTS, self.client.vod_categories)

    def series_categories(self):
        return self.cached("series_cats", TTL_LISTS, self.client.series_categories)

    def categories(self, kind):
        cats = {"live": self.live_categories, "vod": self.vod_categories,
                "series": self.series_categories}[kind]()
        return catalog.visible_categories(cats, self.words, self.hide_adult)

    def live(self, cat=None):
        return self.cached("live:%s" % (cat or "all"), TTL_LISTS,
                           lambda: self.client.live_streams(cat))

    def vod(self, cat=None):
        return self.cached("vod:%s" % (cat or "all"), TTL_LISTS,
                           lambda: self.client.vod_streams(cat))

    def series(self, cat=None):
        return self.cached("series:%s" % (cat or "all"), TTL_LISTS,
                           lambda: self.client.series(cat))

    def visible_all(self, kind):
        items = {"live": self.live, "vod": self.vod, "series": self.series}[kind]()
        return catalog.visible_items(items, self.categories(kind))

    def vod_info(self, vod_id):
        return self.cached("vodinfo:%s" % vod_id, TTL_INFO, lambda: self.client.vod_info(vod_id))

    def series_info(self, series_id):
        return self.cached("seriesinfo:%s" % series_id, TTL_INFO,
                           lambda: self.client.series_info(series_id))

    def epg_table(self, stream_id):
        return self.cached("epgtable:%s" % stream_id, TTL_EPG,
                           lambda: self.client.epg_table(stream_id))

    def programme(self, stream_id):
        return self.cached("epg12:%s" % stream_id, TTL_EPG,
                           lambda: self.client.short_epg(stream_id, limit=12))

    def now_playing(self, streams):
        """{stream_id: listings} for small lists. Bounded in time; failures only cost the line."""
        if not self.show_now or len(streams) > NOW_PLAYING_MAX:
            return {}
        out, missing = {}, []
        for s in streams:
            if not s.get("epg_id"):
                continue
            hit = self.cache.get("epg4:%s" % s["id"], TTL_EPG)
            if hit is None:
                missing.append(s["id"])
            else:
                out[s["id"]] = hit
        if not missing:
            return out
        client = xtream.XtreamClient(self.creds, self.client.fetch, self.client.user_agent,
                                     timeout=min(NOW_PLAYING_TIMEOUT, self.timeout))

        def one(stream_id):
            try:
                return client.short_epg(stream_id, limit=4)
            except Exception:  # noqa: BLE001 - one bad answer must not break the list
                return None

        pool = ThreadPoolExecutor(max_workers=NOW_PLAYING_WORKERS)
        futures = dict((pool.submit(one, sid), sid) for sid in missing)
        done, not_done = wait(list(futures), timeout=NOW_PLAYING_DEADLINE)
        for f in not_done:
            f.cancel()
        pool.shutdown(wait=False)
        for f in done:
            listings = f.result()
            if listings is not None:
                out[futures[f]] = listings
                self.cache.put("epg4:%s" % futures[f], listings)
        return out

    def play_url(self, url):
        if self.custom_ua:
            url += "|User-Agent=" + quote(self.custom_ua)
        return url

    def fingerprint(self):
        """Changes when anything iptvsimple's instance depends on changes (no secrets stored)."""
        raw = "\n".join([self.creds.base, self.creds.username, self.creds.password,
                         self.custom_ua])
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()


# ---- plugin listing -----------------------------------------------------------------------

def _set_info(li, info):
    if not info:
        return
    if hasattr(li, "getVideoInfoTag"):
        tag = li.getVideoInfoTag()
        if info.get("mediatype"):
            tag.setMediaType(info["mediatype"])
        if info.get("title"):
            tag.setTitle(info["title"])
        if info.get("plot"):
            tag.setPlot(info["plot"])
        if info.get("year"):
            tag.setYear(int(info["year"]))
        if info.get("rating") is not None:
            tag.setRating(float(info["rating"]))
        if info.get("duration"):
            tag.setDuration(int(info["duration"]))
        if info.get("genre"):
            tag.setGenres([g.strip() for g in info["genre"].split(",") if g.strip()])
        if info.get("tvshowtitle"):
            tag.setTvShowTitle(info["tvshowtitle"])
        if info.get("season") is not None:
            tag.setSeason(int(info["season"]))
        if info.get("episode") is not None:
            tag.setEpisode(int(info["episode"]))
        if info.get("aired"):
            tag.setFirstAired(info["aired"])
        if info.get("dateadded"):
            tag.setDateAdded(info["dateadded"])
    else:  # Kodi 19
        li.setInfo("video", dict((k, v) for k, v in info.items() if v not in (None, "")))


# ---- saved skin views --------------------------------------------------------------------

_VIEWS = {"path": None}


def use_views_file(path):
    """Views belong to the active profile; the router points us at its file."""
    _VIEWS["path"] = path


def _views_path():
    return _VIEWS["path"] or os.path.join(translate(addon().getAddonInfo("profile")),
                                          "views.json")


def load_views():
    try:
        with open(_views_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return dict((k, v) for k, v in data.items() if isinstance(v, dict))


def _entry(kind):
    value = load_views().get(xbmc.getSkinDir(), {}).get(kind)
    if isinstance(value, dict):  # {"id": 500, "name": "Thumbnail"}
        return value
    return {"id": value, "name": ""}


def saved_view(kind):
    try:
        value = int(_entry(kind).get("id"))
    except (TypeError, ValueError):
        return None
    return value if value >= 50 else None


MEDIA_WINDOWS = (10001, 10002, 10025, 10502)  # programs, pictures, videos, music


def in_media_window():
    """Our listing is in a media window (Videos), not in a Home-screen widget."""
    return (xbmc.getCondVisibility("Window.IsMedia")
            or xbmcgui.getCurrentWindowId() in MEDIA_WINDOWS)


def saved_view_names():
    """{kind: view name} for this skin, for the views screen."""
    out = {}
    for kind in views.VIEW_KINDS:
        if saved_view(kind):
            out[kind] = _entry(kind).get("name") or str(saved_view(kind))
    return out


def save_view_from_click(kind):
    """Started by pressing the first item of a view sample: the list itself has focus, so
    its control id is the view's id."""
    if kind not in views.VIEW_KINDS:
        return False
    shown = xbmc.getInfoLabel("Container.FolderPath")
    try:
        view_id = xbmcgui.Window(xbmcgui.getCurrentWindowId()).getFocusId()
    except RuntimeError:  # nothing has focus
        view_id = -1
    name = xbmc.getInfoLabel("Container.Viewmode")
    log("keep view: kind=%s id=%s name=%s window=%s path=%s" % (
        kind, view_id, name, xbmcgui.getCurrentWindowId(), shown))
    if not (shown.startswith("plugin://%s/" % ADDON_ID) and 50 <= view_id < 10000):
        notify(tr(32256), error=True)
        return False
    data = load_views()
    data.setdefault(xbmc.getSkinDir(), {})[kind] = {"id": view_id, "name": name}
    path = _views_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)
    notify(tr(32255) % (name or str(view_id), tr(views.VIEW_KINDS[kind])))
    return True


def reset_views():
    try:
        os.remove(_views_path())
    except OSError:
        pass
    notify(tr(32232))


MIME = {"ts": "video/mp2t", "m3u8": "application/vnd.apple.mpegurl", "mp4": "video/mp4",
        "mkv": "video/x-matroska", "avi": "video/x-msvideo"}


class Plugin(object):
    def __init__(self, argv):
        self.base = argv[0] if argv else "plugin://%s/" % ADDON_ID
        self.handle = int(argv[1]) if len(argv) > 1 and argv[1].lstrip("-").isdigit() else -1
        query = argv[2] if len(argv) > 2 else ""
        self.params = dict(parse_qsl(query.lstrip("?")))
        self.invoked = self.base + query

    def url(self, route):
        return "%s?%s" % (self.base, urlencode(sorted(route.items()))) if route else self.base

    def render(self, items, content=None, sorts=(), cache=True):
        view = views.view_kind(self.params)
        rows = []
        for it in items:
            li = xbmcgui.ListItem(label=it["label"], offscreen=True)
            if it["art"]:
                li.setArt(it["art"])
            _set_info(li, it["info"])
            if it["playable"]:
                li.setProperty("IsPlayable", "true")
            if it["context"]:
                menu = []
                for label, action, route in it["context"]:
                    cmd = "Container.Update(%s)" if action == "update" else "RunPlugin(%s)"
                    menu.append((label, cmd % self.url(route)))
                li.addContextMenuItems(menu)
            rows.append((self.url(it["route"]), li, it["folder"]))
        xbmcplugin.addDirectoryItems(self.handle, rows, len(rows))
        if content:
            xbmcplugin.setContent(self.handle, content)
        for method in sorts or (xbmcplugin.SORT_METHOD_UNSORTED,):
            xbmcplugin.addSortMethod(self.handle, method)
        xbmcplugin.endOfDirectory(self.handle, succeeded=True, cacheToDisc=cache)
        self.apply_view(view)

    def apply_view(self, kind):
        """Switch to the kept view, but only once Kodi shows this very listing in a media
        window: never a widget, never the folder the user went back to (Kodi saves views per
        folder, so a wrong switch would stick)."""
        try:
            view_id = saved_view(kind)
            if not view_id:
                return
            if not in_media_window():
                log("kept view %d for %s not applied: not in a media window (widget?)" % (
                    view_id, kind), xbmc.LOGDEBUG)
                return
            monitor = xbmc.Monitor()
            for _ in range(100):  # up to 5 s: big lists take a while to show
                if xbmc.getInfoLabel("Container.FolderPath") == self.invoked:
                    break
                if monitor.waitForAbort(0.05):
                    return
            else:
                log("kept view %d for %s not applied: shown=%s wanted=%s" % (
                    view_id, kind, xbmc.getInfoLabel("Container.FolderPath"), self.invoked))
                return
            xbmc.executebuiltin("Container.SetViewMode(%d)" % view_id)
            log("kept view %d applied for %s" % (view_id, kind))
        except Exception as err:  # noqa: BLE001 - a view is never worth an error dialog
            log("could not apply the kept view: %s" % type(err).__name__)

    def fail(self):
        if self.handle >= 0:
            xbmcplugin.endOfDirectory(self.handle, succeeded=False)

    def resolve(self, url, ext):
        li = xbmcgui.ListItem(path=url, offscreen=True)
        li.setContentLookup(False)  # no HEAD request: panels count those as connections
        mime = MIME.get((ext or "").lower())
        if mime:
            li.setMimeType(mime)
        xbmcplugin.setResolvedUrl(self.handle, True, li)

    def resolve_failed(self):
        if self.handle >= 0:
            xbmcplugin.setResolvedUrl(self.handle, False, xbmcgui.ListItem(offscreen=True))


def jsonrpc(method, params):
    raw = xbmc.executeJSONRPC(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                                          "params": params}))
    try:
        return json.loads(raw)
    except ValueError:
        return {"error": {"message": "bad json-rpc answer"}}
