"""Shared helpers for the Val TV tests. Import this first: it puts the addon's lib on sys.path."""
import gzip
import json
import os
import sys
from urllib.parse import parse_qs, urlsplit

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON = os.path.join(REPO, "matrix", "plugin.video.valtream")
LIB = os.path.join(ADDON, "resources", "lib")
if LIB not in sys.path:
    sys.path.insert(0, LIB)

SERVER = "http://fake.example:8080"
USER = "tester"
PASSWORD = "s3cr3t+P@ss/&w"

__all__ = ["REPO", "ADDON", "LIB", "SERVER", "USER", "PASSWORD", "FakeFetch", "jbody"]


def jbody(obj, gz=False):
    raw = json.dumps(obj).encode("utf-8")
    return gzip.compress(raw) if gz else raw


class FakeFetch(object):
    """Stands in for xtream.urllib_fetch. Answers by player_api action.

    routes: {action_or_None: (status, body_bytes[, headers])}. Records every call.
    """

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.calls = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, dict(headers), timeout))
        parts = urlsplit(url)
        qs = parse_qs(parts.query)
        if parts.path.endswith("/player_api.php"):
            key = qs.get("action", [None])[0]
            if "category_id" in qs:
                key = "%s:%s" % (key, qs["category_id"][0])
            for k in ("vod_id", "series_id", "stream_id"):
                if k in qs:
                    key = "%s:%s" % (key, qs[k][0])
        else:
            key = parts.path
        if key not in self.routes:
            base = key.split(":")[0] if key else key
            if base in self.routes:
                key = base
            else:
                return 404, {}, b""
        route = self.routes[key]
        status, body = route[0], route[1]
        hdrs = route[2] if len(route) > 2 else {}
        return status, hdrs, body

    def last_query(self):
        return parse_qs(urlsplit(self.calls[-1][0]).query)
