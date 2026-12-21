# -*- coding: utf-8 -*-
"""The user's own lists of channels, movies and series. Pure Python.

One JSON file per provider account (stream ids belong to an account):
  {"version": 1, "live": [{"id": "1", "name": "...", "items": [item, ...]}], "vod": [...],
   "series": [...]}
Items are snapshots of the normalised API data, so a list opens without the full catalogue.
"""
import json
import os
import threading

KINDS = ("live", "vod", "series")
_VERSION = 1


class ListStore(object):
    def __init__(self, path, default_name="Favourites"):
        self.path = path
        self.default_name = default_name
        self._data = None

    # -- file

    def _load(self):
        if self._data is not None:
            return self._data
        data = {}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        clean = {"version": _VERSION}
        for kind in KINDS:
            lists = data.get(kind)
            clean[kind] = [l for l in lists if _valid(l)] if isinstance(lists, list) else []
        self._data = clean
        return clean

    def _save(self):
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = "%s.%d-%d.tmp" % (self.path, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, self.path)

    def _lists(self, kind):
        data = self._load()
        if not data[kind]:
            data[kind].append({"id": "1", "name": self.default_name, "items": []})
            self._save()
        return data[kind]

    def _find(self, kind, list_id):
        for l in self._lists(kind):
            if l["id"] == list_id:
                return l
        return None

    # -- lists

    def lists(self, kind):
        return [{"id": l["id"], "name": l["name"], "count": len(l["items"])}
                for l in self._lists(kind)]

    def get(self, kind, list_id):
        l = self._find(kind, list_id)
        return None if l is None else {"id": l["id"], "name": l["name"],
                                       "count": len(l["items"])}

    def create(self, kind, name):
        name = (name or "").strip()
        if not name:
            raise ValueError("empty list name")
        lists = self._lists(kind)
        new_id = str(max([int(l["id"]) for l in lists if l["id"].isdigit()] + [0]) + 1)
        lists.append({"id": new_id, "name": name, "items": []})
        self._save()
        return new_id

    def rename(self, kind, list_id, name):
        name = (name or "").strip()
        l = self._find(kind, list_id)
        if l is not None and name:
            l["name"] = name
            self._save()

    def delete(self, kind, list_id):
        data = self._load()
        data[kind] = [l for l in self._lists(kind) if l["id"] != list_id]
        self._save()

    # -- items

    def items(self, kind, list_id):
        l = self._find(kind, list_id)
        return list(l["items"]) if l is not None else []

    def add(self, kind, list_id, item):
        l = self._find(kind, list_id)
        if l is None or any(i.get("id") == item.get("id") for i in l["items"]):
            return False
        l["items"].append(dict(item))
        self._save()
        return True

    def remove(self, kind, list_id, item_id):
        l = self._find(kind, list_id)
        if l is not None:
            l["items"] = [i for i in l["items"] if i.get("id") != item_id]
            self._save()

    def move(self, kind, list_id, item_id, delta):
        l = self._find(kind, list_id)
        if l is None:
            return
        ids = [i.get("id") for i in l["items"]]
        if item_id not in ids:
            return
        a = ids.index(item_id)
        b = a + (1 if delta > 0 else -1)
        if 0 <= b < len(ids):
            l["items"][a], l["items"][b] = l["items"][b], l["items"][a]
            self._save()

    # -- TV guide

    def channel_groups(self):
        """{stream_id: [list names]}: each channel list becomes a TV-guide group."""
        out = {}
        for l in self._lists("live"):
            for i in l["items"]:
                names = out.setdefault(i["id"], [])
                if l["name"] not in names:
                    names.append(l["name"])
        return out

    def list_channels(self):
        """Every channel that is in some list, once, in list order."""
        seen, out = set(), []
        for l in self._lists("live"):
            for i in l["items"]:
                if i["id"] not in seen:
                    seen.add(i["id"])
                    out.append(i)
        return out


def _valid(l):
    return (isinstance(l, dict) and isinstance(l.get("id"), str) and isinstance(l.get("name"), str)
            and isinstance(l.get("items"), list)
            and all(isinstance(i, dict) and isinstance(i.get("id"), str) for i in l["items"]))
