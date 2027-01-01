import sys
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from resources.lib import players, viewmode
from resources.lib.store import Store, search_key
from resources.lib.texts import Texts, wants_greek

BASE, HANDLE = sys.argv[0], int(sys.argv[1])
ADDON = xbmcaddon.Addon()
NAME = ADDON.getAddonInfo("name")
GREEK = wants_greek(ADDON.getSettingInt("language"), xbmc.getLanguage(xbmc.ISO_639_1))
GREEK_TITLES = GREEK and ADDON.getSettingBool("greek_titles")
POSTERS = "https://image.tmdb.org/t/p/w342"
YOUTUBE = "plugin.video.youtube"
text = Texts(GREEK)
views = viewmode.Views(ADDON)


def is_on(addon):
    return xbmc.getCondVisibility(f"System.AddonIsEnabled({addon})")


def installed_players():
    return [key for key, player in players.PLAYERS.items() if is_on(player[0])]


def link(**query):
    return f"{BASE}?{urlencode(query)}"


def folder(label, icon, is_folder=True, **query):
    item = xbmcgui.ListItem(label, offscreen=True)
    item.setArt({"icon": icon, "thumb": icon})
    return link(**query), item, is_folder


def finish(entries, category="", content="", sort=(), view="menu"):
    xbmcplugin.setPluginCategory(HANDLE, category)
    if content:
        xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.addDirectoryItems(HANDLE, entries, len(entries))
    for method, second_column in ((xbmcplugin.SORT_METHOD_UNSORTED, "%D"),) + tuple(sort):
        # %L keeps our own label; Kodi's default would show the bare title, without the year
        xbmcplugin.addSortMethod(HANDLE, method, "%L", second_column)
    # not cached, so a change of language shows at once
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
    views.apply(view, BASE + sys.argv[2])


def main_menu(store):
    finish([
        folder(f"{text('all_lists')} ({len(store.lists())})", "DefaultPlaylist.png", a="lists"),
        folder(text("by_genre"), "DefaultGenre.png", a="genres"),
        folder(text("pick_genres"), "DefaultSets.png", False, a="pick_genres"),
        folder(text("find_lists"), "DefaultAddonsSearch.png", False, a="ask", to="find_lists"),
        folder(text("find_titles"), "DefaultAddonsSearch.png", False, a="ask", to="find_titles"),
        folder(text("settings"), "DefaultAddonService.png", False, a="settings"),
    ])


def list_entries(rows):
    return [folder(f"{row['name']}  [COLOR gray]({row['titles']})[/COLOR]", "DefaultPlaylist.png",
                   a="list", id=row["id"]) for row in rows]


def show_lists(rows, category):
    finish(list_entries(rows), category, view="lists")


def pick_genres(store):
    names = sorted(store.genres_to_combine(), key=lambda name: search_key(text.genre(name)))
    picked = xbmcgui.Dialog().multiselect(text("pick_genres"), [text.genre(name) for name in names])
    if picked:
        xbmc.executebuiltin(f"Container.Update({link(a='combine', g='|'.join(names[i] for i in picked))})")


def show_combination(store, genres):
    label = " + ".join(map(text.genre, genres))
    titles, total = store.titles_with(genres)
    everything = text("all_with", label) if total == len(titles) else text("top_with", len(titles), label)
    first = [folder(f"[B]{everything}[/B]  [COLOR gray]({total})[/COLOR]", "DefaultMovies.png",
                    a="titles_with", g="|".join(genres))] if titles else []
    finish(first + list_entries(store.lists_with(genres)), label, view="lists")


def show_genres(store):
    rows = sorted(((text.genre(row["genre"]), row) for row in store.genres()), key=lambda pair: search_key(pair[0]))
    finish([folder(f"{name}  [COLOR gray]({row['lists']})[/COLOR]", "DefaultGenre.png",
                   a="lists", genre=row["genre"]) for name, row in rows], text("by_genre"))


def about(row):
    """The plot alone: skins already show the rating, genre and director next to it, and a long plot
    needs the room. The few titles without a plot show those facts instead of an empty page."""
    plot = (GREEK and row["plot_el"]) or row["plot"]
    if plot:
        return plot
    lines = []
    if row["rating"]:
        votes = f"{row['votes'] or 0:,}".replace(",", "." if GREEK else ",")
        lines.append(f"IMDb {row['rating']:.1f}" + (f"  ({votes} {text('votes')})" if row["votes"] else ""))
    if row["genres"]:
        lines.append(", ".join(map(text.genre, row["genres"].split(", "))))
    if row["directors"]:
        lines.append(text("directed", row["directors"]))
    return "[CR]".join(lines)


def title_entry(row, installed, setting, trailers=False):
    show = row["kind"] == "show"
    title = (GREEK_TITLES and row["title_el"]) or row["title"]
    year = f" ({row['year']})" if row["year"] else ""
    icon = "DefaultTVShows.png" if show else "DefaultMovies.png"
    item = xbmcgui.ListItem(f"{title}{year}", offscreen=True)
    art = {"icon": icon, "thumb": icon}
    if row["poster"]:
        art["poster"] = art["thumb"] = POSTERS + row["poster"]
    item.setArt(art)
    tag = item.getVideoInfoTag()
    tag.setMediaType("tvshow" if show else "movie")
    tag.setTitle(title)
    tag.setOriginalTitle(row["title"])
    tag.setPlot(about(row))
    ids = {"imdb": row["imdb"]}
    if row["tmdb"]:
        ids["tmdb"] = str(row["tmdb"])
    tag.setUniqueIDs(ids, "imdb")
    tag.setIMDBNumber(row["imdb"])
    if row["year"]:
        tag.setYear(row["year"])
    if row["rating"]:
        tag.setRating(row["rating"], row["votes"] or 0, "imdb", True)
    if row["minutes"]:
        tag.setDuration(row["minutes"] * 60)
    if row["genres"]:
        tag.setGenres(list(map(text.genre, row["genres"].split(", "))))
    if row["directors"]:
        tag.setDirectors(row["directors"].split(", "))
    menu = []
    if trailers and row["trailer"]:
        trailer = f"plugin://{YOUTUBE}/play/?video_id={row['trailer']}"
        tag.setTrailer(trailer)  # the Trailer button in Kodi's information window
        menu.append((text("trailer"), f"PlayMedia({trailer})"))
    if len(players.able(row, installed)) > 1:
        menu.append((text("open_with"), f"RunPlugin({link(a='open', id=row['imdb'], ask=1)})"))
    item.addContextMenuItems(menu)
    player = players.choose(row, setting, installed)
    if player in (None, "ask"):
        return link(a="open", id=row["imdb"]), item, False
    address, how = players.address(player, row)
    if how == "play":
        item.setProperty("IsPlayable", "true")
    return address, item, how == "folder"


def show_titles(rows, category):
    installed = installed_players()
    if not installed:
        xbmcgui.Dialog().notification(NAME, text("no_player"), xbmcgui.NOTIFICATION_WARNING)
    setting = ADDON.getSettingString("player")
    shows = sum(row["kind"] == "show" for row in rows)
    content = "tvshows" if shows * 2 > len(rows) else "movies"
    trailers = is_on(YOUTUBE)
    finish([title_entry(row, installed, setting, trailers) for row in rows], category, content,
           ((xbmcplugin.SORT_METHOD_VIDEO_SORT_TITLE_IGNORE_THE, "%D"), (xbmcplugin.SORT_METHOD_VIDEO_YEAR, "%D"),
            (xbmcplugin.SORT_METHOD_VIDEO_RATING, "%R")), view=content)


def open_title(row, always_ask):
    """Opens a title that has no fixed player: the setting is "ask", or "Open with..." was chosen."""
    usable = players.able(row, installed_players()) if row else []
    if not usable:
        return xbmcgui.Dialog().ok(NAME, text("cannot_open"))
    player = usable[0]
    if always_ask or len(usable) > 1:
        picked = xbmcgui.Dialog().contextmenu([players.PLAYERS[key][1] for key in usable])
        if picked < 0:
            return
        player = usable[picked]
    address, how = players.address(player, row)
    command = {"play": "PlayMedia", "run": "RunPlugin", "folder": "Container.Update"}[how]
    xbmc.executebuiltin(f"{command}({address})")


def views_menu():
    finish([folder(f"{text('view_' + kind)}:  [COLOR gray]{views.kept(kind).get('name') or text('view_default')}[/COLOR]",
                   "DefaultIconInfo.png", a="view_sample", kind=kind) for kind in viewmode.KINDS], text("views"))


def view_sample(store, kind):
    """A screen of this kind. The user picks a view and presses the first item, which keeps it."""
    keep = folder(f"[B]{text('view_keep')}[/B]", "DefaultIconInfo.png", False, a="view_keep", kind=kind)
    if kind in viewmode.CONTENT:
        keep[1].getVideoInfoTag().setMediaType(kind[:-1])
        genre = "TV shows" if kind == "tvshows" else "Adventure"
        entries = [title_entry(row, [], "") for row in store.titles_with([genre])[0][:20]]
    else:
        entries = list_entries(store.lists()[:20])
    finish([keep] + entries, text("view_" + kind), viewmode.CONTENT.get(kind, ""), view=kind)


def view_keep(kind):
    name = views.keep_shown(kind)
    if not name:
        return xbmcgui.Dialog().notification(NAME, text("view_unknown"), xbmcgui.NOTIFICATION_ERROR)
    xbmcgui.Dialog().notification(NAME, text("view_kept", name, text("view_" + kind)))
    xbmc.executebuiltin("Action(Back)")  # to the list of screens, which shows the change


def views_forget():
    views.forget()
    xbmcgui.Dialog().notification(NAME, text("views_forgotten"))


def ask(target):
    # Runs outside a folder and then opens the results, so going back does not show the keyboard again.
    query = xbmcgui.Dialog().input(text(target)).strip()
    if not query:
        return
    if not getattr(Store(GREEK), target)(query):
        xbmcgui.Dialog().notification(NAME, text("no_results", query))
        return
    xbmc.executebuiltin(f"Container.Update({link(a=target, q=query)})")


def run(query):
    params = dict(parse_qsl(query.lstrip("?")))
    action = params.get("a")
    if action == "ask":
        return ask(params["to"])
    if action == "settings":
        return ADDON.openSettings()
    if action == "view_keep":
        return view_keep(params["kind"])
    if action == "views_forget":
        return views_forget()
    if action == "views":
        return views_menu()
    store = Store(GREEK)
    if action == "open":
        return open_title(store.title(params["id"]), "ask" in params)
    if action == "pick_genres":
        return pick_genres(store)
    if action == "view_sample":
        return view_sample(store, params["kind"])
    genres = params.get("g", "").split("|")
    if action == "combine":
        show_combination(store, genres)
    elif action == "titles_with":
        show_titles(store.titles_with(genres)[0], " + ".join(map(text.genre, genres)))
    elif action == "lists":
        genre = params.get("genre")
        show_lists(store.lists(genre), text.genre(genre) if genre else text("all_lists"))
    elif action == "genres":
        show_genres(store)
    elif action == "list":
        show_titles(store.titles(params["id"]), store.list_name(params["id"]))
    elif action == "find_lists":
        show_lists(store.find_lists(params["q"]), text("lists_for", params["q"]))
    elif action == "find_titles":
        show_titles(store.find_titles(params["q"]), text("titles_for", params["q"]))
    else:
        main_menu(store)


if __name__ == "__main__":
    run(sys.argv[2])
