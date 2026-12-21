# -*- coding: utf-8 -*-
"""Xtream Codes API client.

Pure Python (no Kodi imports), so it can be tested with fake responses. The HTTP call is
injected as ``fetch(url, headers, timeout) -> (status, headers, body_bytes)``.

Credentials only ever travel in the provider URLs built here. Anything that may be logged goes
through ``redact()`` first.
"""
import gzip
import hashlib
import json
import re
import socket
import zlib
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, quote_plus, urlencode, urlsplit
from urllib.request import Request, urlopen

DEFAULT_TIMEOUT = 20
_ENDPOINT_FILES = re.compile(r"/(?:get|player_api|xmltv|panel_api)\.php$", re.I)


class XtreamError(Exception):
    """kind: auth, expired, network, bad_response or bad_server."""

    def __init__(self, message, kind="bad_response"):
        Exception.__init__(self, message)
        self.kind = kind


# ---- small coercion helpers -----------------------------------------------------------------

def _int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _float(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out


def _str(value):
    if value is None:
        return ""
    return str(value).strip()


def _year(*values):
    for value in values:
        m = re.search(r"(19|20)\d\d", _str(value))
        if m:
            return int(m.group(0))
    return 0


def _first(value):
    """backdrop_path is a list on most panels, a string on some."""
    if isinstance(value, (list, tuple)):
        for v in value:
            if v:
                return _str(v)
        return ""
    return _str(value)


# ---- server and credentials ------------------------------------------------------------------

def normalize_server(text):
    """Turn what a user types into (base_url, username_or_None, password_or_None).

    Accepts ``host:port``, a trailing slash, any scheme case, and a pasted
    ``get.php?username=..&password=..`` link (user and password are taken from it).
    """
    text = _str(text)
    if not text:
        return "", None, None
    if "://" not in text:
        text = "http://" + text
    try:
        parts = urlsplit(text)
    except ValueError:
        raise XtreamError("Unsupported server address", "bad_server")
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise XtreamError("Unsupported server address", "bad_server")
    netloc = parts.netloc.rsplit("@", 1)[-1]
    if not netloc:
        raise XtreamError("Unsupported server address", "bad_server")
    qs = parse_qs(parts.query)
    user = qs.get("username", [None])[0]
    password = qs.get("password", [None])[0]
    path = _ENDPOINT_FILES.sub("", parts.path).rstrip("/")
    return "%s://%s%s" % (scheme, netloc.lower(), path), user, password


class Credentials(object):
    def __init__(self, server, username, password):
        base, link_user, link_pass = normalize_server(server)
        self.base = base
        self.username = _str(username) or _str(link_user)
        self.password = _str(password) or _str(link_pass)

    def complete(self):
        return bool(self.base and self.username and self.password)

    def account_key(self):
        """Stable id for cache folders. Never contains the password."""
        raw = (self.base + "\n" + self.username).encode("utf-8")
        return hashlib.sha1(raw).hexdigest()[:16]

    def _seg(self):
        return quote(self.username, safe=""), quote(self.password, safe="")


# ---- URL builders ------------------------------------------------------------------------------

def live_url(creds, stream_id, fmt="ts"):
    u, p = creds._seg()
    return "%s/live/%s/%s/%s.%s" % (creds.base, u, p, stream_id, "m3u8" if fmt == "m3u8" else "ts")


def movie_url(creds, stream_id, ext):
    u, p = creds._seg()
    return "%s/movie/%s/%s/%s.%s" % (creds.base, u, p, stream_id, ext or "mp4")


def episode_url(creds, episode_id, ext):
    u, p = creds._seg()
    return "%s/series/%s/%s/%s.%s" % (creds.base, u, p, episode_id, ext or "mp4")


def timeshift_url(creds, stream_id, start_local, minutes):
    """start_local is the listing's server-local 'YYYY-MM-DD HH:MM:SS' string."""
    date, _, clock = _str(start_local).partition(" ")
    hh, mm = (clock.split(":") + ["00", "00"])[:2]
    u, p = creds._seg()
    return "%s/timeshift/%s/%s/%d/%s:%s-%s/%s.ts" % (
        creds.base, u, p, int(minutes), date, hh, mm, stream_id)


def xmltv_url(creds):
    return "%s/xmltv.php?%s" % (
        creds.base, urlencode([("username", creds.username), ("password", creds.password)]))


# ---- redaction ---------------------------------------------------------------------------------

_RE_QUERY = re.compile(r"(?i)\b(username|password)=[^&\s\"'<>]*")
_RE_PATH = re.compile(r"/(live|movie|series|timeshift)/[^/\s]+/[^/\s]+/")
_RE_USERINFO = re.compile(r"(://)[^/@\s]+@")


def redact(text, creds=None):
    """Remove credentials from anything about to be logged or shown."""
    out = _RE_QUERY.sub(r"\1=***", str(text))
    out = _RE_PATH.sub(r"/\1/***/***/", out)
    out = _RE_USERINFO.sub(r"\1***@", out)
    if creds is not None:
        for secret in (creds.password, quote(creds.password, safe=""),
                       quote_plus(creds.password)):
            if secret and len(secret) >= 3:
                out = out.replace(secret, "***")
    return out


# ---- HTTP -----------------------------------------------------------------------------------

def urllib_fetch(url, headers, timeout):
    """Default fetch. Returns (status, headers, body). Raises XtreamError('network')."""
    try:
        resp = urlopen(Request(url, headers=headers), timeout=timeout)
        try:
            return resp.getcode(), dict(resp.headers.items()), resp.read()
        finally:
            resp.close()
    except HTTPError as err:
        try:
            body = err.read()
        except Exception:  # noqa: BLE001 - the body is optional
            body = b""
        hdrs = dict(err.headers.items()) if err.headers is not None else {}
        return err.code, hdrs, body
    except socket.timeout:
        raise XtreamError("The server did not answer in time", "network")
    except URLError as err:
        raise XtreamError("Cannot reach the server (%s)" % _reason(err.reason), "network")
    except (OSError, ValueError) as err:
        raise XtreamError("Cannot reach the server (%s)" % type(err).__name__, "network")


def _reason(reason):
    if isinstance(reason, OSError) and reason.strerror:
        return reason.strerror
    if isinstance(reason, str):
        return reason
    return type(reason).__name__


def _gunzip(body, headers):
    if body[:2] != b"\x1f\x8b":
        return body  # some servers say gzip and send plain text
    try:
        return gzip.decompress(body)
    except (OSError, EOFError, zlib.error):
        raise XtreamError("The server sent a damaged answer", "bad_response")


# ---- client -----------------------------------------------------------------------------------

class XtreamClient(object):
    def __init__(self, creds, fetch=None, user_agent=None, timeout=DEFAULT_TIMEOUT):
        self.creds = creds
        self.fetch = fetch or urllib_fetch
        self.user_agent = user_agent
        self.timeout = timeout

    def _api(self, action=None, **params):
        query = [("username", self.creds.username), ("password", self.creds.password)]
        if action:
            query.append(("action", action))
        for key in sorted(params):
            if params[key] is not None and params[key] != "":
                query.append((key, str(params[key])))
        url = "%s/player_api.php?%s" % (self.creds.base, urlencode(query))
        headers = {"Accept-Encoding": "gzip", "Accept": "application/json"}
        if self.user_agent:
            headers["User-Agent"] = self.user_agent
        try:
            status, hdrs, body = self.fetch(url, headers, self.timeout)
        except XtreamError as err:
            raise XtreamError(redact(err, self.creds), err.kind)
        except Exception as err:  # noqa: BLE001 - any transport failure is a network error
            raise XtreamError("Cannot reach the server (%s)" % type(err).__name__, "network")
        if status in (401, 403):
            raise XtreamError("Wrong username or password (HTTP %d)" % status, "auth")
        if status >= 400:
            raise XtreamError("The server answered HTTP %d" % status, "network")
        text = _gunzip(body or b"", hdrs).decode("utf-8", "replace").strip()
        if not text:
            if action is None:
                raise XtreamError("Wrong username or password (empty answer)", "auth")
            return None
        try:
            data = json.loads(text)
        except ValueError:
            raise XtreamError("The server did not answer like an Xtream Codes server",
                              "bad_response")
        user = data.get("user_info") if isinstance(data, dict) else None
        if action and isinstance(user, dict) and _int(user.get("auth")) != 1:
            # Panels answer every action with the login block when the login is wrong.
            raise XtreamError("Wrong username or password", "auth")
        return data

    def _list(self, action, **params):
        data = self._api(action, **params)
        if isinstance(data, dict):
            data = list(data.values())
        if not isinstance(data, list):
            return []
        return [d for d in data if isinstance(d, dict)]

    # -- account

    def login(self):
        data = self._api()
        if not isinstance(data, dict):
            raise XtreamError("Wrong username or password", "auth")
        user = data.get("user_info") or {}
        if not isinstance(user, dict) or _int(user.get("auth")) != 1:
            raise XtreamError("Wrong username or password", "auth")
        status = _str(user.get("status")) or "Active"
        if status.lower() != "active":
            raise XtreamError("Account status: %s" % status, "expired")
        server = data.get("server_info") or {}
        if not isinstance(server, dict):
            server = {}
        exp = _int(user.get("exp_date"), 0)
        return {
            "status": status,
            "exp_date": exp or None,
            "is_trial": _int(user.get("is_trial")) == 1,
            "active_cons": _int(user.get("active_cons")),
            "max_connections": _int(user.get("max_connections")),
            "formats": [str(f) for f in (user.get("allowed_output_formats") or [])],
            "timezone": _str(server.get("timezone")),
            "server_now": _int(server.get("timestamp_now")) or None,
            "server_time": _str(server.get("time_now")),
        }

    # -- categories

    def _categories(self, action):
        return [{"id": _str(c.get("category_id")), "name": _str(c.get("category_name"))}
                for c in self._list(action) if _str(c.get("category_id"))]

    def live_categories(self):
        return self._categories("get_live_categories")

    def vod_categories(self):
        return self._categories("get_vod_categories")

    def series_categories(self):
        return self._categories("get_series_categories")

    # -- live

    def live_streams(self, category_id=None):
        out = []
        for s in self._list("get_live_streams", category_id=category_id):
            archive = _int(s.get("tv_archive")) == 1
            out.append({
                "id": _str(s.get("stream_id")),
                "name": _str(s.get("name")),
                "icon": _str(s.get("stream_icon")),
                "epg_id": _str(s.get("epg_channel_id")),
                "category_id": _str(s.get("category_id")),
                "archive": archive,
                "archive_days": _int(s.get("tv_archive_duration")) if archive else 0,
                "num": _int(s.get("num")),
            })
        return [s for s in out if s["id"]]

    def short_epg(self, stream_id, limit=2):
        data = self._api("get_short_epg", stream_id=stream_id, limit=limit)
        return _listings(data)

    def epg_table(self, stream_id):
        return _listings(self._api("get_simple_data_table", stream_id=stream_id))

    # -- movies

    def vod_streams(self, category_id=None):
        out = []
        for s in self._list("get_vod_streams", category_id=category_id):
            out.append({
                "id": _str(s.get("stream_id")),
                "name": _str(s.get("name")),
                "icon": _str(s.get("stream_icon")),
                "rating": _float(s.get("rating")),
                "added": _int(s.get("added")),
                "category_id": _str(s.get("category_id")),
                "ext": _str(s.get("container_extension")) or "mp4",
                "year": _year(s.get("year"), s.get("releaseDate")),
            })
        return [s for s in out if s["id"]]

    def vod_info(self, vod_id):
        data = self._api("get_vod_info", vod_id=vod_id)
        data = data if isinstance(data, dict) else {}
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        movie = data.get("movie_data") if isinstance(data.get("movie_data"), dict) else {}
        return {
            "name": _str(movie.get("name") or info.get("name")),
            "plot": _str(info.get("plot") or info.get("description")),
            "genre": _str(info.get("genre")),
            "cast": _str(info.get("cast") or info.get("actors")),
            "director": _str(info.get("director")),
            "year": _year(info.get("releasedate"), info.get("release_date"), info.get("year")),
            "duration": _int(info.get("duration_secs")),
            "rating": _float(info.get("rating")),
            "icon": _str(info.get("movie_image") or info.get("cover_big")),
            "backdrop": _first(info.get("backdrop_path")),
            "trailer": _str(info.get("youtube_trailer")),
            "ext": _str(movie.get("container_extension")),
        }

    # -- series

    def series(self, category_id=None):
        out = []
        for s in self._list("get_series", category_id=category_id):
            out.append({
                "id": _str(s.get("series_id")),
                "name": _str(s.get("name")),
                "icon": _str(s.get("cover")),
                "plot": _str(s.get("plot")),
                "genre": _str(s.get("genre")),
                "cast": _str(s.get("cast")),
                "director": _str(s.get("director")),
                "rating": _float(s.get("rating")),
                "year": _year(s.get("releaseDate"), s.get("release_date"), s.get("year")),
                "backdrop": _first(s.get("backdrop_path")),
                "category_id": _str(s.get("category_id")),
                "added": _int(s.get("last_modified")),
            })
        return [s for s in out if s["id"]]

    def series_info(self, series_id):
        data = self._api("get_series_info", series_id=series_id)
        data = data if isinstance(data, dict) else {}
        raw_info = data.get("info") if isinstance(data.get("info"), dict) else {}
        info = {
            "name": _str(raw_info.get("name")),
            "plot": _str(raw_info.get("plot")),
            "genre": _str(raw_info.get("genre")),
            "cast": _str(raw_info.get("cast")),
            "icon": _str(raw_info.get("cover")),
            "backdrop": _first(raw_info.get("backdrop_path")),
            "rating": _float(raw_info.get("rating")),
            "year": _year(raw_info.get("releaseDate"), raw_info.get("release_date")),
        }
        meta = {}
        for s in data.get("seasons") or []:
            if isinstance(s, dict):
                meta[_int(s.get("season_number"), -1)] = s
        by_season = {}
        for key, ep in _iter_episodes(data.get("episodes")):
            season = _int(ep.get("season"), _int(key, 1))
            by_season.setdefault(season, []).append(_episode(ep, season))
        seasons = []
        for num in sorted(by_season):
            m = meta.get(num, {})
            episodes = sorted(by_season[num], key=lambda e: (e["num"], e["id"]))
            seasons.append({
                "num": num,
                "name": _str(m.get("name")),
                "icon": _str(m.get("cover_big") or m.get("cover")),
                "episodes": episodes,
            })
        return {"info": info, "seasons": seasons}


def _iter_episodes(episodes):
    """Yield (season_key, episode) for the dict, list-of-lists and flat-list shapes."""
    if isinstance(episodes, dict):
        for key, items in episodes.items():
            for ep in items if isinstance(items, list) else []:
                if isinstance(ep, dict):
                    yield key, ep
    elif isinstance(episodes, list):
        for index, items in enumerate(episodes):
            if isinstance(items, list):
                for ep in items:
                    if isinstance(ep, dict):
                        yield index + 1, ep
            elif isinstance(items, dict):
                yield None, items


def _episode(ep, season):
    info = ep.get("info") if isinstance(ep.get("info"), dict) else {}
    return {
        "id": _str(ep.get("id")),
        "num": _int(ep.get("episode_num")),
        "title": _str(ep.get("title")),
        "ext": _str(ep.get("container_extension")) or "mp4",
        "season": season,
        "plot": _str(info.get("plot")),
        "icon": _str(info.get("movie_image") or info.get("cover_big")),
        "duration": _int(info.get("duration_secs")),
        "rating": _float(info.get("rating")),
        "aired": _str(info.get("releasedate") or info.get("air_date")),
    }


def _listings(data):
    if isinstance(data, dict):
        data = data.get("epg_listings")
    if not isinstance(data, list):
        return []
    return [d for d in data if isinstance(d, dict)]
