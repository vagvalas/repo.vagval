# -*- coding: utf-8 -*-
"""plugin:// entry point: maps the 'm' parameter to a screen or an action."""
import os
import time

import xbmc
import xbmcplugin

from . import catalog, epg, guidectl, kodi, views, xtream
from .kodi import tr
from .mylists import ReadOnly

S = xbmcplugin
SORT_LIVE = (S.SORT_METHOD_UNSORTED, S.SORT_METHOD_LABEL)
SORT_VIDEO = (S.SORT_METHOD_UNSORTED, S.SORT_METHOD_LABEL_IGNORE_THE, S.SORT_METHOD_VIDEO_YEAR,
              S.SORT_METHOD_VIDEO_RATING, S.SORT_METHOD_DATEADDED)
RECENT_MAX = 200


# ---- screens (directory listings) ------------------------------------------------------------

def main(p, ctx):
    on = guidectl.is_on(ctx) if ctx.has_creds() else False
    p.render(views.main_menu(tr, ctx.has_creds(), guide_on=on), cache=False)


def cats(p, ctx):
    kind = p.params.get("k", "live")
    p.render(views.categories(tr, kind, ctx.categories(kind)), content="files")


def _channels(p, ctx, streams, list_id=None, cache=False, now=True):
    items = views.channels(tr, streams, ctx.now_playing(streams) if now else None)
    views.add_list_context(tr, "live", items, streams, list_id)
    p.render(items, content="videos", sorts=SORT_LIVE if list_id is None else (), cache=cache)


def _movies(p, ctx, streams, list_id=None, cache=True):
    items = views.add_list_context(tr, "vod", views.movies(tr, streams), streams, list_id)
    p.render(items, content="movies", sorts=SORT_VIDEO if list_id is None else (), cache=cache)


def _shows(p, ctx, shows, list_id=None, cache=True):
    items = views.add_list_context(tr, "series", views.series_list(tr, shows), shows, list_id)
    p.render(items, content="tvshows", sorts=SORT_VIDEO if list_id is None else (), cache=cache)


def live(p, ctx):
    _channels(p, ctx, ctx.live(p.params.get("c")))


def _recent(items):
    return sorted(items, key=lambda i: i.get("added") or 0, reverse=True)[:RECENT_MAX]


def vod(p, ctx):
    cat = p.params.get("c")
    _movies(p, ctx, _recent(ctx.visible_all("vod")) if cat == "recent" else ctx.vod(cat))


def series(p, ctx):
    cat = p.params.get("c")
    _shows(p, ctx, _recent(ctx.visible_all("series")) if cat == "recent" else ctx.series(cat))


def seasons(p, ctx):
    sid = p.params["s"]
    p.render(views.seasons(tr, sid, ctx.series_info(sid)), content="seasons")


def episodes(p, ctx):
    data = ctx.series_info(p.params["s"])
    p.render(views.episodes(tr, data, int(p.params.get("n", "1"))), content="episodes",
             sorts=(S.SORT_METHOD_EPISODE, S.SORT_METHOD_LABEL))


def catchup(p, ctx):
    p.render(views.catchup_channels(tr, ctx.visible_all("live")), content="videos",
             sorts=SORT_LIVE)


def _days(p, ctx):
    archive_days = int(p.params.get("ad") or 7)
    days = epg.catchup_days(ctx.epg_table(p.params["id"]), archive_days=archive_days)
    return days, archive_days


def catchup_days(p, ctx):
    days, archive_days = _days(p, ctx)
    if not days:
        kodi.notify(tr(32035))
    p.render(views.catchup_days(tr, p.params["id"], days, archive_days), cache=False)


def catchup_day(p, ctx):
    days, _ = _days(p, ctx)
    programmes = dict(days).get(p.params.get("day"), [])
    p.render(views.catchup_programmes(tr, p.params["id"], programmes), content="videos",
             cache=False)


def search(p, ctx):
    kind = p.params.get("k")
    if not kind:
        p.render(views.search_menu(tr), cache=False)
        return
    query = p.params.get("q")
    if not query:
        query = kodi.keyboard(tr(32014))
        p.fail()
        if query:
            route = {"m": "search", "k": kind, "q": query}
            xbmc.executebuiltin("Container.Update(%s)" % p.url(route))
        return
    found = catalog.search(ctx.visible_all(kind), query)
    if not found:
        kodi.notify(tr(32113))
    if kind == "live":
        _channels(p, ctx, found, now=False)  # a search may find hundreds: no now-playing
    else:
        {"vod": _movies, "series": _shows}[kind](p, ctx, found, cache=False)


def guide(p, ctx):
    p.render(views.guide_menu(tr, guidectl.is_on(ctx)), cache=False)


def my(p, ctx):
    kind = p.params.get("k", "live")
    p.render(views.my_lists(tr, kind, ctx.lists().lists(kind)), cache=False)


def mylist(p, ctx):
    kind, list_id = p.params.get("k", "live"), p.params.get("l", "")
    items = ctx.lists().items(kind, list_id)
    if not items:
        kodi.notify(tr(32216), ms=6000)
    {"live": _channels, "vod": _movies, "series": _shows}[kind](p, ctx, items, list_id=list_id,
                                                                  cache=False)


# ---- playback ---------------------------------------------------------------------------------

def play(p, ctx):
    ctx.check_creds()
    kind, sid = p.params.get("k"), p.params["id"]
    if kind == "live":
        url, ext = xtream.live_url(ctx.creds, sid, ctx.fmt), ctx.fmt
    elif kind == "vod":
        ext = p.params.get("x") or "mp4"
        url = xtream.movie_url(ctx.creds, sid, ext)
    elif kind == "ep":
        ext = p.params.get("x") or "mp4"
        url = xtream.episode_url(ctx.creds, sid, ext)
    elif kind == "ts":
        url, ext = xtream.timeshift_url(ctx.creds, sid, p.params["st"], p.params["d"]), "ts"
    else:
        raise ValueError("unknown kind")
    ctx.log("play %s %s" % (kind, url))
    p.resolve(ctx.play_url(url), ext)


# ---- actions (RunPlugin, no listing) -------------------------------------------------------

def settings(p, ctx):
    ctx.addon.openSettings()


def account(p, ctx):
    ctx.check_creds()
    acc = ctx.client.login()
    kodi.text("%s - %s" % (kodi.NAME, tr(32016)), views.account_text(tr, acc))


def test(p, ctx):
    if not ctx.has_creds():
        kodi.ok(tr(32126))
        return
    ctx.check_creds()
    acc = ctx.client.login()
    if acc.get("exp_date"):
        kodi.ok(tr(32110) % views._date(acc["exp_date"], time.localtime))
    else:
        kodi.ok(tr(32111))


def programme(p, ctx):
    listings = ctx.programme(p.params["id"])
    kodi.text(tr(32030), views.programme_text(tr, listings))


def vod_info(p, ctx):
    info = ctx.vod_info(p.params["id"])
    kodi.text(info.get("name") or kodi.NAME, views.movie_text(tr, info))


def clear_cache(p, ctx):
    ctx.clear_cache()
    kodi.notify(tr(32114))


def _lists_changed(ctx, kind):
    if kind == "live":
        guidectl.lists_changed(ctx)


def list_new(p, ctx):
    kind = p.params.get("k", "live")
    name = kodi.keyboard(tr(32205))
    if name:
        ctx.lists().create(kind, name)
        xbmc.executebuiltin("Container.Refresh")


def list_rename(p, ctx):
    kind, list_id = p.params.get("k", "live"), p.params.get("l", "")
    store = ctx.lists()
    current = store.get(kind, list_id)
    if current is None:
        return
    name = kodi.keyboard(tr(32206), current["name"])
    if name and name != current["name"]:
        store.rename(kind, list_id, name)
        xbmc.executebuiltin("Container.Refresh")
        _lists_changed(ctx, kind)


def list_delete(p, ctx):
    kind, list_id = p.params.get("k", "live"), p.params.get("l", "")
    store = ctx.lists()
    current = store.get(kind, list_id)
    if current is None or not kodi.yesno(tr(32208) % current["name"]):
        return
    store.delete(kind, list_id)
    xbmc.executebuiltin("Container.Refresh")
    _lists_changed(ctx, kind)


def list_add(p, ctx):
    kind, item_id = p.params.get("k", "live"), p.params.get("id", "")
    entry = ctx.find_item(kind, item_id, p.params.get("c") or None)
    if entry is None:
        kodi.notify(tr(32105), error=True)
        return
    store = ctx.lists()
    lists = store.lists(kind)
    choice = kodi.select(tr(32217), [l["name"] for l in lists] + ["+ " + tr(32204)])
    if choice < 0:
        return
    if choice == len(lists):
        name = kodi.keyboard(tr(32205))
        if not name:
            return
        list_id = store.create(kind, name)
    else:
        list_id = lists[choice]["id"]
    name = store.get(kind, list_id)["name"]
    if store.add(kind, list_id, entry):
        kodi.notify(tr(32213) % name)
        _lists_changed(ctx, kind)
    else:
        kodi.notify(tr(32214) % name)


def list_remove(p, ctx):
    kind, list_id = p.params.get("k", "live"), p.params.get("l", "")
    store = ctx.lists()
    store.remove(kind, list_id, p.params.get("id", ""))
    xbmc.executebuiltin("Container.Refresh")
    _lists_changed(ctx, kind)


def list_move(p, ctx):
    kind, list_id = p.params.get("k", "live"), p.params.get("l", "")
    ctx.lists().move(kind, list_id, p.params.get("id", ""), int(p.params.get("d") or 1))
    xbmc.executebuiltin("Container.Refresh")


def views_reset(p, ctx):
    kodi.reset_views()
    xbmc.executebuiltin("Container.Refresh")


def views_screen(p, ctx):
    p.render(views.views_menu(tr, kodi.saved_view_names()), cache=False)


def view_pick(p, ctx):
    kind = p.params.get("v", "menu")
    info = ctx.addon.getAddonInfo
    icon = os.path.join(info("path"), "resources", "icon.png")
    fanart = os.path.join(info("path"), "resources", "fanart.jpg")
    p.render(views.view_sample(tr, kind, icon, fanart), content=views.VIEW_CONTENT.get(kind),
             cache=False)


def view_save(p, ctx):
    if kodi.save_view_from_click(p.params.get("v", "")):
        xbmc.executebuiltin("Action(Back)")  # back to the views screen, which shows the change


def guide_on(p, ctx):
    guidectl.enable(ctx, interactive=True)


def guide_off(p, ctx):
    guidectl.disable(ctx)


def guide_open(p, ctx):
    xbmc.executebuiltin("ActivateWindow(TVGuide)")


def noop(p, ctx):
    pass


LISTINGS = {"": main, "cats": cats, "live": live, "vod": vod, "series": series,
            "seasons": seasons, "episodes": episodes, "cu": catchup, "cudays": catchup_days,
            "cuday": catchup_day, "search": search, "guide": guide, "my": my, "mylist": mylist,
            "views": views_screen, "viewpick": view_pick}
ACTIONS = {"settings": settings, "account": account, "test": test, "epg": programme,
           "vodinfo": vod_info, "clear_cache": clear_cache, "guide_on": guide_on,
           "guide_off": guide_off, "guide_open": guide_open, "noop": noop,
           "list_new": list_new, "list_ren": list_rename, "list_del": list_delete,
           "list_add": list_add, "list_rm": list_remove, "list_mv": list_move,
           "views_reset": views_reset, "viewsave": view_save}


def run(argv, fetch=None):
    p = kodi.Plugin(argv)
    mode = p.params.get("m", "")
    ctx = None
    try:
        ctx = kodi.Context(fetch)
        if mode == "play":
            play(p, ctx)
        elif mode in ACTIONS:
            ACTIONS[mode](p, ctx)
        else:
            LISTINGS.get(mode, main)(p, ctx)
    except ReadOnly:
        kodi.ok(tr(32218))
        _fail(p, mode)
    except xtream.XtreamError as err:
        _log(ctx, "%s failed: %s" % (mode or "main", err), xbmc.LOGWARNING)
        kodi.ok(kodi.error_text(err))
        _fail(p, mode)
    except Exception as err:  # noqa: BLE001 - never show a traceback with a URL in it
        _log(ctx, "%s crashed: %s: %s" % (mode or "main", type(err).__name__, err),
             xbmc.LOGERROR)
        kodi.notify(tr(32105), error=True)
        _fail(p, mode)


def _log(ctx, msg, level):
    if ctx is not None:
        ctx.log(msg, level)
    else:
        kodi.log(msg, level)


def _fail(p, mode):
    if mode == "play":
        p.resolve_failed()
    elif mode not in ACTIONS:
        p.fail()
