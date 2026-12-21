# -*- coding: utf-8 -*-
"""Small JSON file cache with a time-to-live. Pure Python."""
import hashlib
import json
import os
import re
import shutil
import time

_FORMAT = 1


class FileCache(object):
    def __init__(self, root, clock=time.time):
        self.root = root
        self.clock = clock

    def path_for(self, key):
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", key)[:60]
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
        return os.path.join(self.root, "%s-%s.json" % (safe, digest))

    def get(self, key, ttl):
        try:
            with open(self.path_for(key), "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("f") != _FORMAT:
            return None
        try:
            age = self.clock() - float(data["t"])
        except (KeyError, TypeError, ValueError):
            return None
        if age < 0 or age > ttl:
            return None
        return data.get("v")

    def put(self, key, value):
        path = self.path_for(key)
        tmp = path + ".tmp"
        try:
            if not os.path.isdir(self.root):
                os.makedirs(self.root)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"f": _FORMAT, "t": self.clock(), "v": value}, f,
                          ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, path)
        except OSError:
            # A full or read-only disk only costs speed.
            try:
                os.remove(tmp)
            except OSError:
                pass

    def clear(self):
        shutil.rmtree(self.root, ignore_errors=True)
