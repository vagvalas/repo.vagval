# -*- coding: utf-8 -*-
"""A tiny fake Xtream Codes server, for the Val TV tests and local demos.

It serves made-up categories, channels, movies, series and EPG. With --media it also serves
short ffmpeg-made clips for every stream URL (Range supported), so playback can be shown
without any real provider.

    python tests/valtream_fake_server.py --port 8899 --user demo --password demo --media /tmp/clips
"""
import argparse
import base64
import json
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

LIVE_CATS = [("1", "GR | Ειδήσεις"), ("2", "GR | Ταινίες"), ("3", "UK | Sport"), ("4", "XXX Adult")]
LIVE = [  # id, name, category, epg id, archive days
    (101, "ΕΡΤ1 HD", "1", "ert1.gr", 3),
    (102, "ΕΡΤ News", "1", "ertnews.gr", 0),
    (103, "Βουλή TV", "1", "", 0),
    (201, "Cine Demo 1", "2", "cine1.gr", 2),
    (301, "Sport Demo UK", "3", "sport.uk", 0),
    (401, "Adult Demo", "4", "adult.x", 0),
]
VOD_CATS = [("10", "GR | Ελληνικές Ταινίες"), ("11", "EN | Movies")]
VOD = [  # id, name, category, ext, year, rating, added
    (501, "Η Δοκιμαστική Ταινία", "10", "mp4", 2024, "7.8", 1766000000),
    (502, "Demo Movie Two", "11", "mp4", 2019, "6.1", 1765000000),
    (503, "Παλιά Ταινία", "10", "mp4", 1965, "8.4", 1700000000),
]
SERIES_CATS = [("20", "GR | Σειρές")]
SERIES = [(77, "Η Δοκιμαστική Σειρά", "20", 2022), (78, "Demo Show", "20", 2020)]

PROGRAMMES = ["Ειδήσεις", "Καιρός", "Ταινία της ημέρας", "Ντοκιμαντέρ", "Αθλητικά", "Μουσική"]


def _b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _epg(stream_id, archive_days, now=None, past_hours=None, future_hours=12):
    """One-hour programmes around 'now', aligned to the hour."""
    now = int(now or time.time())
    start_hour = now - now % 3600
    past = past_hours if past_hours is not None else max(archive_days * 24, 2)
    out = []
    for i in range(-past, future_hours):
        start = start_hour + i * 3600
        title = "%s %s" % (PROGRAMMES[(i + stream_id) % len(PROGRAMMES)], time.strftime(
            "%H:%M", time.localtime(start)))
        out.append({
            "id": str(start), "epg_id": str(stream_id), "lang": "el",
            "title": _b64(title), "description": _b64("Περιγραφή για: " + title),
            "start": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(start)),
            "end": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(start + 3600)),
            "start_timestamp": str(start), "stop_timestamp": str(start + 3600),
            "now_playing": 1 if start <= now < start + 3600 else 0,
            "has_archive": 1 if archive_days and start + 3600 <= now else 0,
        })
    return out


class FakeXtream(object):
    def __init__(self, user="tester", password="s3cr3t+P@ss/&w", media_dir=None, base=""):
        self.user, self.password = user, password
        self.media_dir = media_dir
        self.base = base  # http://host:port, for logo URLs
        self.requests = []

    # -- JSON API

    def api(self, qs):
        if qs.get("username", [""])[0] != self.user or qs.get("password", [""])[0] != self.password:
            return {"user_info": {"auth": 0}}
        action = qs.get("action", [None])[0]
        cat = qs.get("category_id", [None])[0]
        logo = self.base + "/logo.png" if self.base else ""
        if action is None:
            return {"user_info": {"username": self.user, "password": self.password, "auth": 1,
                                  "status": "Active", "exp_date": str(int(time.time()) + 90 * 86400),
                                  "is_trial": "0", "active_cons": "0", "max_connections": "2",
                                  "allowed_output_formats": ["m3u8", "ts"]},
                    "server_info": {"url": "localhost", "port": "8899", "server_protocol": "http",
                                    "timezone": "Europe/Athens",
                                    "timestamp_now": int(time.time()),
                                    "time_now": time.strftime("%Y-%m-%d %H:%M:%S")}}
        if action == "get_live_categories":
            return [{"category_id": c, "category_name": n, "parent_id": 0} for c, n in LIVE_CATS]
        if action == "get_live_streams":
            return [{"num": i + 1, "name": n, "stream_type": "live", "stream_id": sid,
                     "stream_icon": logo, "epg_channel_id": epg or None, "added": "1700000000",
                     "category_id": c, "custom_sid": "", "tv_archive": 1 if days else 0,
                     "direct_source": "", "tv_archive_duration": days}
                    for i, (sid, n, c, epg, days) in enumerate(LIVE) if cat in (None, c)]
        if action == "get_vod_categories":
            return [{"category_id": c, "category_name": n, "parent_id": 0} for c, n in VOD_CATS]
        if action == "get_vod_streams":
            return [{"num": i + 1, "name": n, "stream_type": "movie", "stream_id": sid,
                     "stream_icon": logo, "rating": r, "added": str(added), "category_id": c,
                     "container_extension": ext, "year": str(y)}
                    for i, (sid, n, c, ext, y, r, added) in enumerate(VOD) if cat in (None, c)]
        if action == "get_vod_info":
            vid = qs.get("vod_id", ["0"])[0]
            for sid, n, c, ext, y, r, _added in VOD:
                if str(sid) == vid:
                    return {"info": {"plot": "Υπόθεση της ταινίας «%s»." % n, "genre": "Δράμα",
                                     "director": "Demo Director", "cast": "Α. Ηθοποιός, Β. Ηθοποιός",
                                     "releasedate": "%d-01-01" % y, "duration_secs": 60,
                                     "rating": r, "movie_image": logo},
                            "movie_data": {"stream_id": sid, "name": n,
                                           "container_extension": ext}}
            return {"info": [], "movie_data": []}
        if action == "get_series_categories":
            return [{"category_id": c, "category_name": n, "parent_id": 0} for c, n in SERIES_CATS]
        if action == "get_series":
            return [{"num": i + 1, "name": n, "series_id": sid, "cover": logo,
                     "plot": "Η υπόθεση της σειράς «%s»." % n, "genre": "Κωμωδία",
                     "releaseDate": "%d-09-01" % y, "rating": "7", "last_modified": "1766000000",
                     "backdrop_path": [], "category_id": c}
                    for i, (sid, n, c, y) in enumerate(SERIES) if cat in (None, c)]
        if action == "get_series_info":
            sid = int(qs.get("series_id", ["0"])[0] or 0)
            eps = {}
            for season in (1, 2):
                eps[str(season)] = [{"id": str(sid * 1000 + season * 100 + e), "episode_num": e,
                                     "title": "Επεισόδιο %d" % e, "container_extension": "mp4",
                                     "season": season,
                                     "info": {"plot": "Σεζόν %d, επεισόδιο %d." % (season, e),
                                              "duration_secs": 60, "movie_image": logo}}
                                    for e in (1, 2, 3)]
            name = dict((s, n) for s, n, _c, _y in SERIES).get(sid, "")
            return {"seasons": [{"season_number": 1, "name": "Σεζόν 1"}],
                    "info": {"name": name, "plot": "Υπόθεση", "cover": logo},
                    "episodes": eps}
        if action in ("get_short_epg", "get_simple_data_table"):
            stream_id = int(qs.get("stream_id", ["0"])[0] or 0)
            days = dict((s, d) for s, _n, _c, epg, d in LIVE if epg).get(stream_id)
            if days is None:
                return {"epg_listings": []}
            listings = _epg(stream_id, days)
            if action == "get_short_epg":
                now = time.time()
                limit = int(qs.get("limit", ["4"])[0] or 4)
                listings = [l for l in listings if int(l["stop_timestamp"]) > now][:limit]
            return {"epg_listings": listings}
        return []

    def xmltv(self):
        lines = ['<?xml version="1.0" encoding="utf-8" ?>', "<tv>"]
        for sid, n, _c, epg, days in LIVE:
            if epg:
                lines.append('<channel id="%s"><display-name>%s</display-name></channel>' % (epg, n))
        for sid, n, _c, epg, days in LIVE:
            if not epg:
                continue
            for l in _epg(sid, days, past_hours=6, future_hours=24):
                st = time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(int(l["start_timestamp"])))
                en = time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(int(l["stop_timestamp"])))
                title = base64.b64decode(l["title"]).decode("utf-8")
                lines.append('<programme start="%s" stop="%s" channel="%s"><title>%s</title>'
                             '<desc>Demo</desc></programme>' % (st, en, epg, title))
        lines.append("</tv>")
        return "\n".join(lines).encode("utf-8")

    # -- media

    def clip(self, kind):
        if not self.media_dir:
            return None
        name = {"live": "live.ts", "timeshift": "live.ts"}.get(kind, "vod.mp4")
        return os.path.join(self.media_dir, name)


def make_clips(media_dir):
    """Short test clips: a 'live' TS and a VOD MP4 (needs ffmpeg)."""
    os.makedirs(media_dir, exist_ok=True)
    jobs = [("live.ts", ["-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25:d=60",
                         "-f", "lavfi", "-i", "sine=f=440:d=60",
                         "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                         "-c:a", "aac", "-f", "mpegts"]),
            ("vod.mp4", ["-f", "lavfi", "-i", "smptehdbars=s=1280x720:r=25:d=60",
                         "-f", "lavfi", "-i", "sine=f=660:d=60",
                         "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                         "-c:a", "aac", "-movflags", "+faststart"])]
    for name, args in jobs:
        path = os.path.join(media_dir, name)
        if not os.path.exists(path):
            subprocess.check_call(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"] + args
                                  + [path])


def make_handler(fake, logo_path=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # keep the console quiet; paths hold credentials
            pass

        def _send(self, status, body, ctype="application/json", extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            parts = urlsplit(self.path)
            qs = parse_qs(parts.query)
            fake.requests.append(self.path)
            if parts.path == "/player_api.php":
                return self._send(200, json.dumps(fake.api(qs), ensure_ascii=False).encode("utf-8"))
            if parts.path == "/xmltv.php":
                if qs.get("password", [""])[0] != fake.password:
                    return self._send(401, b"")
                return self._send(200, fake.xmltv(), "application/xml")
            if parts.path == "/logo.png" and logo_path:
                with open(logo_path, "rb") as f:
                    return self._send(200, f.read(), "image/png")
            m = re.match(r"^/(live|movie|series|timeshift)/([^/]+)/([^/]+)/", parts.path)
            if m:
                if unquote(m.group(3)) != fake.password:
                    return self._send(403, b"")
                path = fake.clip(m.group(1))
                if not path or not os.path.exists(path):
                    return self._send(404, b"")
                return self._file(path)
            return self._send(404, b"")

        def _file(self, path):
            size = os.path.getsize(path)
            ctype = "video/mp2t" if path.endswith(".ts") else "video/mp4"
            start, end = 0, size - 1
            rng = self.headers.get("Range")
            status = 200
            if rng:
                m = re.match(r"bytes=(\d*)-(\d*)", rng)
                if m:
                    if m.group(1):
                        start = int(m.group(1))
                        end = int(m.group(2)) if m.group(2) else size - 1
                    elif m.group(2):
                        start = size - int(m.group(2))
                    end = min(end, size - 1)
                    status = 206
            length = end - start + 1
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status == 206:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.end_headers()
            if self.command == "HEAD":
                return
            with open(path, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(65536, left))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    left -= len(chunk)

    return Handler


def start(port=0, user="tester", password="s3cr3t+P@ss/&w", media_dir=None, logo_path=None,
          host="127.0.0.1"):
    """Start in a background thread. Returns (server, fake, base_url)."""
    fake = FakeXtream(user, password, media_dir)
    server = ThreadingHTTPServer((host, port), make_handler(fake, logo_path))
    server.daemon_threads = True
    base = "http://%s:%d" % (host, server.server_address[1])
    fake.base = base
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, fake, base


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--user", default="demo")
    ap.add_argument("--password", default="demo")
    ap.add_argument("--media", help="folder for ffmpeg-made clips (made if missing)")
    args = ap.parse_args()
    if args.media:
        make_clips(args.media)
    here = os.path.dirname(os.path.abspath(__file__))
    logo = os.path.join(here, "..", "matrix", "plugin.video.valtream", "resources", "icon.png")
    server, _fake, base = start(args.port, args.user, args.password, args.media, logo, args.host)
    print("Fake Xtream server on %s (user %s)" % (base, args.user), flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
