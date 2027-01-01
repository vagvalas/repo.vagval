"""The add-ons that can open a title, and the address each of them understands.

Every add-on has its own addresses, so a new one needs an entry here; there is no
common way to hand a title to an unknown add-on. Which of these are installed is
found out while running.

An address comes with the way to use it:
    play    Kodi plays it (the add-on answers with a stream)
    run     the add-on is started and plays, or shows its own window
    folder  a listing, such as the seasons of a show
"""
from urllib.parse import urlencode


def _url(addon, **query):
    return f"plugin://{addon}/?{urlencode({k: v for k, v in query.items() if v})}"


def _umbrella(title):
    # It searches by title, so it always gets the English one; it finds missing ids itself.
    ids = {"year": title["year"], "imdb": title["imdb"], "tmdb": title["tmdb"]}
    if title["kind"] == "movie":
        return _url("plugin.video.umbrella", action="play_Item", title=title["title"], **ids), "play"
    return _url("plugin.video.umbrella", action="seasons", tvshowtitle=title["title"], **ids), "folder"


def _red_light(title):
    # Red Light refuses to be told to play by another add-on, so a movie opens on its own page there.
    if title["kind"] == "movie":
        return _url("plugin.video.redlight", mode="extras_menu_choice", media_type="movie", tmdb_id=title["tmdb"],
                    is_external="true"), "run"
    return _url("plugin.video.redlight", mode="build_season_list", tmdb_id=title["tmdb"]), "folder"


def _fen_light(title):
    if title["kind"] == "movie":
        return _url("plugin.video.fenlight", mode="playback.media", media_type="movie", tmdb_id=title["tmdb"]), "run"
    return _url("plugin.video.fenlight", mode="build_season_list", tmdb_id=title["tmdb"]), "folder"


# setting value: (add-on, name, address, needs the TMDB id)
PLAYERS = {
    "umbrella": ("plugin.video.umbrella", "Umbrella", _umbrella, False),
    "redlight": ("plugin.video.redlight", "Red Light", _red_light, True),
    "fenlight": ("plugin.video.fenlight", "Fen Light+", _fen_light, True),
}


def able(title, installed):
    """The installed players, in order, that can open this title."""
    if title["kind"] == "other":
        return []
    return [key for key in installed if title["tmdb"] or not PLAYERS[key][3]]


def choose(title, setting, installed):
    """The player to use without asking, "ask" if the user has to pick, None if nothing can open it."""
    usable = able(title, installed)
    if not usable:
        return None
    if setting in usable:
        return setting
    return usable[0] if len(usable) == 1 else "ask"


def address(key, title):
    return PLAYERS[key][2](title)
