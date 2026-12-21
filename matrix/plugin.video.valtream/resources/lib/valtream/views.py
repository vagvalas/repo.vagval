# -*- coding: utf-8 -*-
"""Turns API data into list items. Pure Python: the Kodi layer renders them.

An item is a dict:
  label, route (dict of plugin params, never credentials), folder, playable,
  art (dict), info (dict of generic keys), context [(label, action, route)], sort.
``action`` is "run" (RunPlugin) or "update" (Container.Update).
Labels come from ``tr(string_id)`` so the strings live in the .po files.
"""
import time

from . import epg

GREY = "FF9E9E9E"

S_ENTER_DETAILS = 32001
S_LIVE, S_MOVIES, S_SERIES, S_CATCHUP, S_SEARCH, S_GUIDE, S_ACCOUNT, S_SETTINGS = (
    32010, 32011, 32012, 32013, 32014, 32015, 32016, 32017)
S_RECENT = 32021
S_PROGRAMME, S_CATCHUP_CTX, S_DETAILS = 32030, 32031, 32032
S_NOW, S_NEXT = 32033, 32034
S_SEASON, S_EPISODE = 32040, 32043
S_TODAY, S_YESTERDAY = 32041, 32042
S_WEEKDAYS = (32050, 32051, 32052, 32053, 32054, 32055, 32056)  # Monday..Sunday
S_NO_EPG = 32035
S_ACC_STATUS, S_ACC_EXPIRES, S_ACC_NEVER, S_ACC_CONNS, S_ACC_TRIAL, S_ACC_TZ = (
    32060, 32061, 32062, 32063, 32064, 32065)
S_YES, S_NO = 32066, 32067
S_GUIDE_ON, S_GUIDE_OFF, S_GUIDE_REFRESH, S_GUIDE_OPEN = 32070, 32071, 32072, 32073
S_GUIDE_STATE_ON, S_GUIDE_STATE_OFF = 32074, 32075
S_GENRE, S_DIRECTOR, S_CAST, S_YEAR = 32080, 32081, 32082, 32083
S_MY = {"live": 32200, "vod": 32201, "series": 32202}
S_NEW_LIST, S_RENAME_LIST, S_DELETE_LIST = 32204, 32206, 32207
S_ADD_TO_LIST, S_REMOVE_FROM_LIST, S_MOVE_UP, S_MOVE_DOWN = 32209, 32210, 32211, 32212
VIEW_KINDS = {"menu": 32240, "categories": 32241, "channels": 32242, "movies": 32243,
              "tvshows": 32244, "seasons": 32245, "episodes": 32246, "programmes": 32247}
MY_ICONS = {"live": "DefaultAddonPVRClient.png", "vod": "DefaultMovies.png",
            "series": "DefaultTVShows.png"}


def item(label, route, folder=True, playable=False, art=None, info=None, context=None):
    return {"label": label, "route": route, "folder": folder, "playable": playable,
            "art": art or {}, "info": info or {}, "context": context or []}


def _hhmm(ts, to_local):
    return time.strftime("%H:%M", to_local(ts))


def _date(ts, to_local):
    return time.strftime("%d/%m/%Y", to_local(ts))


# ---- menus ----------------------------------------------------------------------------------

def main_menu(tr, has_creds, guide_on=False, member_name=None):
    settings = item(tr(S_SETTINGS), {"m": "settings"}, folder=False,
                    art={"icon": "DefaultAddonService.png"})
    profile = item(tr(S_PROFILE_OF) % member_name, {"m": "who"},
                   art={"icon": "DefaultUser.png"}) if member_name else None
    if not has_creds:
        first = item(tr(S_ADD_PROFILE), {"m": "prof_add"}, folder=False,
                     art={"icon": "DefaultUser.png"})
        return [first] + ([profile] if profile else []) + [settings]
    return [
        item("[B]%s[/B]" % tr(S_MY["live"]), {"m": "my", "k": "live"},
             art={"icon": "DefaultFavourites.png"}),
        item("[B]%s[/B]" % tr(S_MY["vod"]), {"m": "my", "k": "vod"},
             art={"icon": "DefaultFavourites.png"}),
        item("[B]%s[/B]" % tr(S_MY["series"]), {"m": "my", "k": "series"},
             art={"icon": "DefaultFavourites.png"}),
        item(tr(S_LIVE), {"m": "cats", "k": "live"}, art={"icon": "DefaultAddonPVRClient.png"}),
        item(tr(S_MOVIES), {"m": "cats", "k": "vod"}, art={"icon": "DefaultMovies.png"}),
        item(tr(S_SERIES), {"m": "cats", "k": "series"}, art={"icon": "DefaultTVShows.png"}),
        item(tr(S_CATCHUP), {"m": "cu"}, art={"icon": "DefaultYear.png"}),
        item(tr(S_SEARCH), {"m": "search"}, art={"icon": "DefaultAddonsSearch.png"}),
        item(tr(S_GUIDE_STATE_ON if guide_on else S_GUIDE), {"m": "guide"},
             art={"icon": "DefaultTVShows.png"}),
        item(tr(S_ACCOUNT), {"m": "account"}, folder=False, art={"icon": "DefaultUser.png"}),
    ] + ([profile] if profile else []) + [settings]


def search_menu(tr):
    return [item(tr(S_LIVE), {"m": "search", "k": "live"}, art={"icon": "DefaultAddonPVRClient.png"}),
            item(tr(S_MOVIES), {"m": "search", "k": "vod"}, art={"icon": "DefaultMovies.png"}),
            item(tr(S_SERIES), {"m": "search", "k": "series"}, art={"icon": "DefaultTVShows.png"})]


def guide_menu(tr, active, owner_name=""):
    head = tr(S_GUIDE_STATE_ON if active else S_GUIDE_STATE_OFF)
    if active and owner_name:
        head = "%s (%s)" % (head, owner_name)
    items = [item(head, {"m": "noop"}, folder=False, art={"icon": "DefaultIconInfo.png"})]
    if active:
        items += [item(tr(S_GUIDE_OPEN), {"m": "guide_open"}, folder=False,
                       art={"icon": "DefaultAddonPVRClient.png"}),
                  item(tr(S_GUIDE_REFRESH), {"m": "guide_on"}, folder=False,
                       art={"icon": "DefaultAddonService.png"}),
                  item(tr(S_GUIDE_OFF), {"m": "guide_off"}, folder=False,
                       art={"icon": "DefaultAddonNone.png"})]
    else:
        items.append(item(tr(S_GUIDE_ON), {"m": "guide_on"}, folder=False,
                          art={"icon": "DefaultAddonPVRClient.png"}))
    return items


def categories(tr, kind, cats):
    out = []
    if kind in ("vod", "series"):
        out.append(item("[B]%s[/B]" % tr(S_RECENT), {"m": kind, "c": "recent"},
                        art={"icon": "DefaultRecentlyAddedMovies.png" if kind == "vod"
                             else "DefaultRecentlyAddedEpisodes.png"}))
    for c in cats:
        out.append(item(c["name"], {"m": kind, "c": c["id"]}, art={"icon": "DefaultFolder.png"}))
    return out


# ---- live -------------------------------------------------------------------------------------

def _channel_context(tr, s):
    ctx = [(tr(S_PROGRAMME), "run", {"m": "epg", "id": s["id"]})]
    if s.get("archive"):
        ctx.append((tr(S_CATCHUP_CTX), "update",
                    {"m": "cudays", "id": s["id"], "ad": str(s.get("archive_days") or 7)}))
    return ctx


def channels(tr, streams, nowplaying=None, now=None, to_local=time.localtime):
    nowplaying = nowplaying or {}
    out = []
    for s in streams:
        label, plot = s["name"], ""
        listings = nowplaying.get(s["id"])
        if listings:
            cur, nxt = epg.now_next(listings, now)
            lines = []
            if cur:
                label = "%s [COLOR %s]| %s[/COLOR]" % (s["name"], GREY, cur["title"])
                lines.append("[B]%s %s-%s[/B] %s" % (tr(S_NOW), _hhmm(cur["start"], to_local),
                                                    _hhmm(cur["end"], to_local), cur["title"]))
                if cur["desc"]:
                    lines.append(cur["desc"])
            if nxt:
                lines.append("")
                lines.append("[B]%s %s[/B] %s" % (tr(S_NEXT), _hhmm(nxt["start"], to_local),
                                                 nxt["title"]))
            plot = "\n".join(lines).strip()
        logo = s.get("icon") or "DefaultTVShows.png"
        out.append(item(label, {"m": "play", "k": "live", "id": s["id"]}, folder=False,
                        playable=True, art={"icon": logo, "thumb": logo},
                        info={"title": s["name"], "plot": plot, "mediatype": "video"},
                        context=_channel_context(tr, s)))
    return out


def catchup_channels(tr, streams):
    out = []
    for s in streams:
        if not s.get("archive"):
            continue
        logo = s.get("icon") or "DefaultTVShows.png"
        out.append(item(s["name"], {"m": "cudays", "id": s["id"],
                                    "ad": str(s.get("archive_days") or 7)},
                        art={"icon": logo, "thumb": logo}, info={"title": s["name"]}))
    return out


def day_label(tr, day_key, now=None, to_local=time.localtime):
    now = time.time() if now is None else now
    today = time.strftime("%Y-%m-%d", to_local(now))
    yesterday = time.strftime("%Y-%m-%d", to_local(now - 86400))
    if day_key == today:
        return tr(S_TODAY)
    if day_key == yesterday:
        return tr(S_YESTERDAY)
    t = time.strptime(day_key, "%Y-%m-%d")
    return "%s %02d/%02d" % (tr(S_WEEKDAYS[t.tm_wday]), t.tm_mday, t.tm_mon)


def catchup_days(tr, stream_id, days, archive_days, now=None, to_local=time.localtime):
    return [item("%s  [COLOR %s](%d)[/COLOR]" % (day_label(tr, key, now, to_local), GREY, len(p)),
                 {"m": "cuday", "id": stream_id, "day": key, "ad": str(archive_days)},
                 art={"icon": "DefaultYear.png"})
            for key, p in days]


def catchup_programmes(tr, stream_id, programmes, to_local=time.localtime):
    out = []
    for p in programmes:
        label = "%s  %s" % (_hhmm(p["start"], to_local), p["title"])
        out.append(item(label, {"m": "play", "k": "ts", "id": stream_id,
                                "st": p["start_local"], "d": str(epg.minutes(p))},
                        folder=False, playable=True, art={"icon": "DefaultTVShows.png"},
                        info={"title": p["title"], "plot": p["desc"],
                              "duration": epg.minutes(p) * 60, "mediatype": "video"}))
    return out


def programme_text(tr, listings, now=None, to_local=time.localtime, limit=12):
    now = time.time() if now is None else now
    rows = [l for l in [epg.decode_listing(r) for r in listings] if l["end"] > now]
    rows.sort(key=lambda l: l["start"])
    if not rows:
        return tr(S_NO_EPG)
    lines = []
    for l in rows[:limit]:
        lines.append("[B]%s-%s[/B]  %s" % (_hhmm(l["start"], to_local), _hhmm(l["end"], to_local),
                                          l["title"]))
        if l["desc"]:
            lines.append("[COLOR %s]%s[/COLOR]" % (GREY, l["desc"]))
    return "\n".join(lines)


# ---- movies and series ----------------------------------------------------------------------

def _dateadded(ts, to_local=time.localtime):
    return time.strftime("%Y-%m-%d %H:%M:%S", to_local(ts)) if ts else ""


def movies(tr, streams):
    out = []
    for s in streams:
        icon = s.get("icon") or "DefaultVideo.png"
        info = {"title": s["name"], "mediatype": "movie", "year": s.get("year") or 0,
                "rating": s.get("rating"), "dateadded": _dateadded(s.get("added"))}
        out.append(item(s["name"], {"m": "play", "k": "vod", "id": s["id"], "x": s["ext"]},
                        folder=False, playable=True,
                        art={"icon": icon, "thumb": icon, "poster": icon}, info=info,
                        context=[(tr(S_DETAILS), "run", {"m": "vodinfo", "id": s["id"]})]))
    return out


def series_list(tr, shows):
    out = []
    for s in shows:
        icon = s.get("icon") or "DefaultTVShows.png"
        art = {"icon": icon, "thumb": icon, "poster": icon}
        if s.get("backdrop"):
            art["fanart"] = s["backdrop"]
        info = {"title": s["name"], "tvshowtitle": s["name"], "plot": s.get("plot", ""),
                "genre": s.get("genre", ""), "year": s.get("year") or 0,
                "rating": s.get("rating"), "mediatype": "tvshow",
                "dateadded": _dateadded(s.get("added"))}
        out.append(item(s["name"], {"m": "seasons", "s": s["id"]}, art=art, info=info))
    return out


def seasons(tr, series_id, data):
    show = data["info"]
    out = []
    for s in data["seasons"]:
        icon = s.get("icon") or show.get("icon") or "DefaultTVShows.png"
        art = {"icon": icon, "thumb": icon, "poster": icon}
        if show.get("backdrop"):
            art["fanart"] = show["backdrop"]
        label = s.get("name") or (tr(S_SEASON) % s["num"])
        out.append(item(label, {"m": "episodes", "s": series_id, "n": str(s["num"])}, art=art,
                        info={"title": label, "tvshowtitle": show.get("name", ""),
                              "season": s["num"], "plot": show.get("plot", ""),
                              "mediatype": "season"}))
    return out


def episodes(tr, data, season_num):
    show = data["info"]
    season = next((s for s in data["seasons"] if s["num"] == season_num), None)
    out = []
    for e in (season or {}).get("episodes", []):
        title = e.get("title") or (tr(S_EPISODE) % e["num"])
        label = "%02d. %s" % (e["num"], title) if e["num"] else title
        icon = e.get("icon") or show.get("icon") or "DefaultTVShows.png"
        art = {"icon": icon, "thumb": icon}
        if show.get("backdrop"):
            art["fanart"] = show["backdrop"]
        out.append(item(label, {"m": "play", "k": "ep", "id": e["id"], "x": e["ext"]},
                        folder=False, playable=True, art=art,
                        info={"title": title, "tvshowtitle": show.get("name", ""),
                              "season": season_num, "episode": e["num"], "plot": e.get("plot", ""),
                              "duration": e.get("duration") or 0, "aired": e.get("aired", ""),
                              "rating": e.get("rating"), "mediatype": "episode"}))
    return out


# ---- text dialogs ----------------------------------------------------------------------------

def movie_text(tr, info):
    lines = []
    if info.get("plot"):
        lines.append(info["plot"])
    for key, sid in (("genre", S_GENRE), ("director", S_DIRECTOR), ("cast", S_CAST)):
        if info.get(key):
            lines.append("[B]%s:[/B] %s" % (tr(sid), info[key]))
    if info.get("year"):
        lines.append("[B]%s:[/B] %d" % (tr(S_YEAR), info["year"]))
    return "\n\n".join(lines) or "-"


def account_text(tr, acc, to_local=time.localtime):
    exp = _date(acc["exp_date"], to_local) if acc.get("exp_date") else tr(S_ACC_NEVER)
    return "\n".join([
        "[B]%s:[/B] %s" % (tr(S_ACC_STATUS), acc.get("status", "")),
        "[B]%s:[/B] %s" % (tr(S_ACC_EXPIRES), exp),
        "[B]%s:[/B] %d / %d" % (tr(S_ACC_CONNS), acc.get("active_cons", 0),
                               acc.get("max_connections", 0)),
        "[B]%s:[/B] %s" % (tr(S_ACC_TRIAL), tr(S_YES if acc.get("is_trial") else S_NO)),
        "[B]%s:[/B] %s" % (tr(S_ACC_TZ), acc.get("timezone") or "-"),
    ])


# ---- my lists ---------------------------------------------------------------------------------

def my_lists(tr, kind, lists):
    out = []
    for l in lists:
        label = "%s  [COLOR %s](%d)[/COLOR]" % (l["name"], GREY, l["count"])
        out.append(item(label, {"m": "mylist", "k": kind, "l": l["id"]},
                        art={"icon": MY_ICONS[kind]},
                        context=[(tr(S_RENAME_LIST), "run", {"m": "list_ren", "k": kind,
                                                             "l": l["id"]}),
                                 (tr(S_DELETE_LIST), "run", {"m": "list_del", "k": kind,
                                                             "l": l["id"]})]))
    out.append(item("[B]+ %s[/B]" % tr(S_NEW_LIST), {"m": "list_new", "k": kind}, folder=False,
                    art={"icon": "DefaultAddSource.png"}))
    return out


def add_list_context(tr, kind, items, sources, list_id=None):
    """Add 'Add to list' (and, inside a list, remove/move) to rendered items, in place."""
    for it, src in zip(items, sources):
        ctx = [(tr(S_ADD_TO_LIST), "run", {"m": "list_add", "k": kind, "id": src["id"],
                                           "c": src.get("category_id", "")})]
        if list_id is not None:
            base = {"k": kind, "l": list_id, "id": src["id"]}
            ctx += [(tr(S_REMOVE_FROM_LIST), "run", dict(base, m="list_rm")),
                    (tr(S_MOVE_UP), "run", dict(base, m="list_mv", d="-1")),
                    (tr(S_MOVE_DOWN), "run", dict(base, m="list_mv", d="1"))]
        it["context"] = ctx + it["context"]
    return items


_MODE_VIEWS = {"": "menu", "cats": "categories", "live": "channels", "vod": "movies",
               "series": "tvshows", "seasons": "seasons", "episodes": "episodes",
               "cu": "channels", "cudays": "menu", "cuday": "programmes", "guide": "menu",
               "my": "menu", "who": "menu", "profiles": "menu", "prof_edit": "menu"}
_KIND_VIEWS = {"live": "channels", "vod": "movies", "series": "tvshows"}


VIEW_CONTENT = {"menu": None, "categories": "files", "channels": "videos", "movies": "movies",
                "tvshows": "tvshows", "seasons": "seasons", "episodes": "episodes",
                "programmes": "videos"}
VIEW_TITLES = {"menu": 32260, "categories": 32261, "channels": 32262, "movies": 32263,
               "tvshows": 32264, "seasons": 32265, "episodes": 32266, "programmes": 32267}
VIEW_ORDER = ("categories", "channels", "movies", "tvshows", "seasons", "episodes",
              "programmes", "menu")
S_VIEW_DEFAULT, S_VIEW_KEEP_HERE, S_VIEW_SAMPLE = 32252, 32253, 32254
S_PROFILE_OF, S_NEW_PROFILE, S_MANAGE_PROFILES, S_ADD_PROFILE = 32317, 32318, 32319, 32333
S_P_NAME, S_P_SERVER, S_P_USER, S_P_PASS, S_P_FMT, S_P_FILTER, S_P_ADULT, S_P_PIN = (
    32320, 32321, 32322, 32323, 32324, 32325, 32326, 32327)
S_P_TEST, S_P_DELETE, S_P_ALL = 32328, 32329, 32330
S_FMT_TS, S_FMT_HLS = 30005, 30006


def views_menu(tr, names):
    """One entry per kind of screen, with the view kept for it (or the skin's default)."""
    out = []
    for kind in VIEW_ORDER:
        current = names.get(kind) or tr(S_VIEW_DEFAULT)
        out.append(item("%s: [COLOR %s]%s[/COLOR]" % (tr(VIEW_TITLES[kind]), GREY, current),
                        {"m": "viewpick", "v": kind}, art={"icon": "DefaultIconInfo.png"}))
    return out


def view_sample(tr, kind, icon="", fanart=""):
    """A screen of the given kind: the user picks a view in the skin's side menu, then presses
    the first item to keep it."""
    art = {"icon": icon, "thumb": icon, "poster": icon, "fanart": fanart}
    mediatype = {"movies": "movie", "tvshows": "tvshow", "seasons": "season",
                 "episodes": "episode"}.get(kind, "video")
    out = [item("[B]%s[/B]" % tr(S_VIEW_KEEP_HERE), {"m": "viewsave", "v": kind}, folder=False,
                art=dict(art, icon="DefaultIconInfo.png", thumb="DefaultIconInfo.png"),
                info={"title": tr(S_VIEW_KEEP_HERE), "mediatype": mediatype})]
    for n in range(1, 9):
        label = tr(S_VIEW_SAMPLE) % n
        out.append(item(label, {"m": "noop"}, folder=False, art=dict(art),
                        info={"title": label, "mediatype": mediatype, "plot": label}))
    return out


def view_kind(params):
    """Which kind of screen a plugin URL shows (views are kept per kind)."""
    mode = params.get("m", "")
    if mode == "viewpick":
        return params.get("v") if params.get("v") in VIEW_KINDS else "menu"
    if mode == "mylist" or (mode == "search" and params.get("q")):
        return _KIND_VIEWS.get(params.get("k"), "menu")
    return _MODE_VIEWS.get(mode, "menu")


# ---- family profiles ---------------------------------------------------------------------------

def _profile_label(tr, p):
    return "%s  [COLOR %s]PIN[/COLOR]" % (p["name"], GREY) if p.get("pin") else p["name"]


def picker(tr, profiles, can_add):
    """'Who's watching?'"""
    out = [item(_profile_label(tr, p), {"m": "prof_use", "p": p["id"]}, folder=False,
                art={"icon": "DefaultUser.png", "thumb": "DefaultUser.png"})
           for p in profiles]
    if can_add:
        out.append(item("[B]+ %s[/B]" % tr(S_NEW_PROFILE), {"m": "prof_add"}, folder=False,
                        art={"icon": "DefaultAddSource.png"}))
    out.append(item(tr(S_MANAGE_PROFILES), {"m": "profiles"},
                    art={"icon": "DefaultAddonService.png"}))
    return out


def manage_profiles(tr, profiles, can_add):
    out = [item(_profile_label(tr, p), {"m": "prof_edit", "p": p["id"]},
                art={"icon": "DefaultUser.png", "thumb": "DefaultUser.png"})
           for p in profiles]
    if can_add:
        out.append(item("[B]+ %s[/B]" % tr(S_NEW_PROFILE), {"m": "prof_add"}, folder=False,
                        art={"icon": "DefaultAddSource.png"}))
    return out


def profile_fields(tr, p, server_base):
    """The edit screen of one profile. The password is never shown."""
    def row(sid, value, field):
        label = "%s: [COLOR %s]%s[/COLOR]" % (tr(sid), GREY, value) if value is not None \
            else tr(sid)
        return item(label, {"m": "prof_set", "p": p["id"], "f": field}, folder=False,
                    art={"icon": "DefaultAddonService.png"})
    yes, no = tr(S_YES), tr(S_NO)
    return [
        row(S_P_NAME, p["name"], "name"),
        row(S_P_SERVER, server_base or "-", "server"),
        row(S_P_USER, p.get("username") or "-", "username"),
        row(S_P_PASS, "\u2022" * 6 if p.get("password") else "-", "password"),
        row(S_P_FMT, tr(S_FMT_HLS if p.get("fmt") == "m3u8" else S_FMT_TS), "fmt"),
        row(S_P_FILTER, p.get("filter") or tr(S_P_ALL), "filter"),
        row(S_P_ADULT, yes if p.get("hide_adult", True) else no, "hide_adult"),
        row(S_P_PIN, yes if p.get("pin") else no, "pin"),
        row(S_P_TEST, None, "test"),
        item("[COLOR FFE57373]%s[/COLOR]" % tr(S_P_DELETE),
             {"m": "prof_set", "p": p["id"], "f": "delete"}, folder=False,
             art={"icon": "DefaultAddonNone.png"}),
    ]
