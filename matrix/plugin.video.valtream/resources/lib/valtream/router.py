# -*- coding: utf-8 -*-
"""plugin:// entry point: maps the 'm' parameter to a screen or an action."""
import os
import shutil
import time

import xbmc
import xbmcplugin

from . import catalog, epg, guidectl, kodi, views, xtream
from .kodi import tr
from .mylists import ReadOnly
from .profiles import MAX_PROFILES

S = xbmcplugin
SORT_LIVE = (S.SORT_METHOD_UNSORTED, S.SORT_METHOD_LABEL)
SORT_VIDEO = (S.SORT_METHOD_UNSORTED, S.SORT_METHOD_LABEL_IGNORE_THE, S.SORT_METHOD_VIDEO_YEAR,
              S.SORT_METHOD_VIDEO_RATING, S.SORT_METHOD_DATEADDED)
RECENT_MAX = 200


# ---- screens (directory listings) ------------------------------------------------------------

def main(p, ctx):
    if (ctx.member is not None and not getattr(p, "just_chosen", False)
            and kodi.coming_from_outside() and _needs_picker(ctx)):
        # Val TV is being opened, not navigated: ask "Who's watching?" (and PINs) again.
        kodi.set_active_member(None)
        kodi.forget_unlocked()
        ctx.use(None)
        if not _resolve_member(p, ctx, ""):
            return
    on = guidectl.is_on(ctx) if ctx.has_creds() else False
    name = ctx.member["name"] if ctx.member else None
    p.render(views.main_menu(tr, ctx.has_creds(), guide_on=on, member_name=name), cache=False)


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
    owner = ctx.profiles.get(guidectl.guide_owner(ctx) or "")
    p.render(views.guide_menu(tr, guidectl.is_on(ctx), owner["name"] if owner else ""),
             cache=False)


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
    owner_id = guidectl.guide_owner(ctx)
    if guidectl.is_on(ctx) and owner_id and owner_id != ctx.member_id:
        owner = ctx.profiles.get(owner_id)
        if owner and not kodi.yesno(tr(32335) % (owner["name"], ctx.member["name"])):
            guidectl.refresh(kodi.Context(ctx._fetch, member_id=owner_id), force=True)
            kodi.notify(tr(32072))
            return
    if ctx.member and ctx.member.get("pin") and not kodi.yesno(tr(32336)):
        return
    guidectl.enable(ctx, interactive=True)


def guide_off(p, ctx):
    guidectl.disable(ctx)


def guide_open(p, ctx):
    xbmc.executebuiltin("ActivateWindow(TVGuide)")


def noop(p, ctx):
    pass


# ---- family profiles ---------------------------------------------------------------------------

PROFILE_FIELDS_FOR_GUIDE = ("server", "username", "password", "fmt", "filter", "hide_adult")


def _unlock(ctx, pid, fresh=False):
    """True when the profile has no PIN, was unlocked in this visit (unless ``fresh``), or the
    right PIN is typed now."""
    member = ctx.profiles.get(pid)
    if member is None:
        return False
    if not member.get("pin") or (kodi.is_unlocked(pid) and not fresh):
        return True
    pin = kodi.ask_pin(tr(32310) % member["name"])
    if pin is None:
        return False
    if not ctx.profiles.check_pin(pid, pin):
        kodi.notify(tr(32311), error=True)
        xbmc.Monitor().waitForAbort(1)  # slows down guessing
        return False
    kodi.mark_unlocked(pid)
    return True


def _needs_picker(ctx):
    members = ctx.profiles.profiles()
    return len(members) > 1 or any(m.get("pin") for m in members)


def _activate(ctx, pid):
    kodi.set_active_member(pid)
    ctx.profiles.set_last(pid)
    ctx.use(pid)
    kodi.use_views_file(ctx.views_path())


def _resolve_member(p, ctx, mode):
    """No profile chosen in this visit. Returns True to go on with ``mode``."""
    members = ctx.profiles.profiles()
    if not members:
        if mode == "":
            return True  # the main menu offers "Add a profile"
        kodi.ok(tr(32126))
        _fail(p, mode)
        return False
    if mode == "":
        if len(members) > 1:
            who(p, ctx)  # "Who's watching?"
            return False
        if _unlock(ctx, members[0]["id"]):
            _activate(ctx, members[0]["id"])
            return True
        who(p, ctx)
        return False
    # A favourite, widget or TV-guide link: the last profile, for this one run only, so the
    # next person who opens Val TV still gets "Who's watching?".
    pid = ctx.profiles.last()
    member = ctx.profiles.get(pid)
    needs_pin = bool(member.get("pin")) and not kodi.is_unlocked(pid)
    if needs_pin and mode != "play" and not kodi.in_media_window():
        _fail(p, mode)  # a Home-screen widget: no PIN dialogs popping up at start
        return False
    if not _unlock(ctx, pid):
        _fail(p, mode)
        return False
    ctx.use(pid)
    return True


def who(p, ctx):
    members = ctx.profiles.profiles()
    p.render(views.picker(tr, members, len(members) < MAX_PROFILES), cache=False)


def profiles_screen(p, ctx):
    members = ctx.profiles.profiles()
    p.render(views.manage_profiles(tr, members, len(members) < MAX_PROFILES), cache=False)


def profile_edit(p, ctx):
    pid = p.params.get("p", "")
    member = ctx.profiles.get(pid)
    if member is None or not _unlock(ctx, pid):
        p.fail()
        return
    try:
        base = xtream.normalize_server(member["server"])[0]
    except xtream.XtreamError:
        base = member["server"]
    p.render(views.profile_fields(tr, member, base), cache=False)


def profile_use(p, ctx):
    pid = p.params.get("p", "")
    if _unlock(ctx, pid):
        leaving = kodi.active_member_id()
        if leaving and leaving != pid:
            kodi.forget_unlocked(leaving)  # the next person needs the PIN again
        _activate(ctx, pid)
        xbmc.executebuiltin("Container.Update(%s,replace)" % p.base)


def _new_pin(ctx, pid):
    first = kodi.ask_pin(tr(32312))
    if first is None:
        return False
    if not (len(first) == 4 and first.isdigit()):
        kodi.notify(tr(32315), error=True)
        return False
    if kodi.ask_pin(tr(32313)) != first:
        kodi.notify(tr(32314), error=True)
        return False
    ctx.profiles.set_pin(pid, first)
    kodi.mark_unlocked(pid)
    return True


def _ask_login():
    """(server, username, password) typed by the user, or None when cancelled."""
    server = kodi.keyboard(tr(30001), "http://")
    if not server:
        return None
    try:
        _base, link_user, link_pass = xtream.normalize_server(server)
    except xtream.XtreamError:
        kodi.ok(tr(32104))
        return None
    username = link_user or kodi.keyboard(tr(30002))
    if not username:
        return None
    password = link_pass or kodi.keyboard(tr(30003), hidden=True)
    if not password:
        return None
    return _base, username, password  # never keep a pasted link with the password in it


def _login_ok(ctx, server, username, password):
    """Try the login; a failure may still be saved if the user says so."""
    try:
        client = xtream.XtreamClient(xtream.Credentials(server, username, password),
                                     ctx._fetch, user_agent=ctx.custom_ua or xbmc.getUserAgent(),
                                     timeout=ctx.timeout)
        client.login()
        return True
    except xtream.XtreamError as err:
        return kodi.yesno("%s\n\n%s" % (kodi.error_text(err), tr(32306)))


def profile_add(p, ctx):
    members = ctx.profiles.profiles()
    if len(members) >= MAX_PROFILES:
        kodi.ok(tr(32305))
        return
    name = kodi.keyboard(tr(32302))
    if not name:
        return
    login, fmt = None, "ts"
    if members:
        options = [tr(32309) % m["name"] for m in members] + [tr(32304)]
        choice = kodi.select(tr(32303), options)
        if choice < 0:
            return
        if choice < len(members):
            src = members[choice]
            if src.get("pin") and not _unlock(ctx, src["id"], fresh=True):
                return  # a locked profile's login is not handed out without its PIN
            login, fmt = (src["server"], src["username"], src["password"]), src["fmt"]
    if login is None:
        login = _ask_login()
        if login is None or not _login_ok(ctx, *login):
            return
    pid = ctx.profiles.create(name, login[0], login[1], login[2], fmt=fmt)
    if kodi.yesno(tr(32307)) and not _new_pin(ctx, pid):
        kodi.ok(tr(32337))
    kodi.mark_unlocked(pid)  # whoever made it knows its PIN
    if ctx.member is None:
        _activate(ctx, pid)
    kodi.notify(tr(32308) % name)
    xbmc.executebuiltin("Container.Refresh")


def profile_set(p, ctx):
    pid, field = p.params.get("p", ""), p.params.get("f", "")
    member = ctx.profiles.get(pid)
    if member is None or not _unlock(ctx, pid, fresh=field in ("pin", "delete")):
        return
    store = ctx.profiles
    if field == "name":
        value = kodi.keyboard(tr(32320), member["name"])
        if value:
            store.update(pid, name=value)
    elif field == "server":
        try:
            shown = xtream.normalize_server(member["server"])[0]
        except xtream.XtreamError:
            shown = ""
        value = kodi.keyboard(tr(30001), shown or "http://")
        if not value:
            return
        try:
            base, link_user, link_pass = xtream.normalize_server(value)
        except xtream.XtreamError:
            kodi.ok(tr(32104))
            return
        changes = {"server": base}
        if link_user and link_pass:
            changes.update(username=link_user, password=link_pass)
        store.update(pid, **changes)
    elif field == "username":
        value = kodi.keyboard(tr(30002), member["username"])
        if value:
            store.update(pid, username=value)
    elif field == "password":
        value = kodi.keyboard(tr(30003), hidden=True)
        if value:
            store.update(pid, password=value)
    elif field == "fmt":
        store.update(pid, fmt="ts" if member["fmt"] == "m3u8" else "m3u8")
    elif field == "filter":
        value = kodi.keyboard(tr(32325), member["filter"], allow_empty=True)
        if value is not None:
            store.update(pid, filter=value)
    elif field == "hide_adult":
        store.update(pid, hide_adult=not member["hide_adult"])
    elif field == "pin":
        if member.get("pin"):
            choice = kodi.select(tr(32327), [tr(32331), tr(32332)])
            if choice == 0:
                _new_pin(ctx, pid)
            elif choice == 1:
                store.set_pin(pid, None)
        else:
            _new_pin(ctx, pid)
    elif field == "test":
        other = kodi.Context(ctx._fetch, member_id=pid)
        other.check_creds()
        acc = other.client.login()
        if acc.get("exp_date"):
            kodi.ok(tr(32110) % views._date(acc["exp_date"], time.localtime))
        else:
            kodi.ok(tr(32111))
        return
    elif field == "delete":
        _delete_profile(p, ctx, member)
        return
    if field in PROFILE_FIELDS_FOR_GUIDE and guidectl.guide_owner(ctx) == pid:
        try:
            guidectl.refresh(kodi.Context(ctx._fetch, member_id=pid), settings_changed=True)
        except Exception as err:  # noqa: BLE001 - the profile change itself is done
            ctx.log("guide update after a profile change failed: %s" % type(err).__name__)
    xbmc.executebuiltin("Container.Refresh")


def _delete_profile(p, ctx, member):
    pid = member["id"]
    if not kodi.yesno(tr(32316) % member["name"]):
        return
    if guidectl.guide_owner(ctx) == pid:
        guidectl.disable(ctx)
    ctx.profiles.delete(pid)
    shutil.rmtree(ctx.member_dir(pid), ignore_errors=True)
    kodi.forget_unlocked(pid)
    if kodi.active_member_id() == pid:
        kodi.set_active_member(None)
    kodi.notify(tr(32334))
    xbmc.executebuiltin("Container.Update(%s,replace)" % p.url({"m": "profiles"}))


LISTINGS = {"": main, "cats": cats, "live": live, "vod": vod, "series": series,
            "seasons": seasons, "episodes": episodes, "cu": catchup, "cudays": catchup_days,
            "cuday": catchup_day, "search": search, "guide": guide, "my": my, "mylist": mylist,
            "views": views_screen, "viewpick": view_pick, "who": who,
            "profiles": profiles_screen, "prof_edit": profile_edit}
ACTIONS = {"settings": settings, "account": account, "test": test, "epg": programme,
           "vodinfo": vod_info, "clear_cache": clear_cache, "guide_on": guide_on,
           "guide_off": guide_off, "guide_open": guide_open, "noop": noop,
           "list_new": list_new, "list_ren": list_rename, "list_del": list_delete,
           "list_add": list_add, "list_rm": list_remove, "list_mv": list_move,
           "views_reset": views_reset, "viewsave": view_save, "prof_use": profile_use,
           "prof_add": profile_add, "prof_set": profile_set}
# These work before a profile is chosen (they choose, make or change profiles).
NO_PROFILE_NEEDED = ("who", "profiles", "prof_edit", "prof_use", "prof_add", "prof_set",
                     "settings", "clear_cache", "noop")


def run(argv, fetch=None):
    p = kodi.Plugin(argv)
    mode = p.params.get("m", "")
    ctx = None
    try:
        ctx = kodi.Context(fetch)
        if ctx.member is None and mode not in NO_PROFILE_NEEDED:
            if not _resolve_member(p, ctx, mode):
                return
            p.just_chosen = True  # chosen in this very run: no second "Who's watching?"
        kodi.use_views_file(ctx.views_path())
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
