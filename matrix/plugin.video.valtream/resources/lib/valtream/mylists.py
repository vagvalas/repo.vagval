# -*- coding: utf-8 -*-
"""The user's own lists of channels, movies and series. Pure Python.

One JSON file per provider account (stream ids belong to an account):
  {"version": 1, "next": {"live": 3, ...},
   "live": [{"id": "1", "name": "...", "items": [item, ...]}], "vod": [...], "series": [...]}
Items are snapshots of the normalised API data, so a list opens without the full catalogue.

- Reading never writes: a kind with no lists shows a default "Favourites" list that is only
  saved on its first change.
- List ids are never reused (shortcuts and widgets point at them).
- Every change re-reads the file first, so two Kodi processes do not undo each other.
- A file from a newer Val TV is opened read-only; unknown keys are kept when saving.
"""
import json
import os
import threading
import time

KINDS = ("live", "vod", "series")
_VERSION = 1


class ReadOnly(Exception):
    """The lists were saved by a newer Val TV."""


class ListStore(object):
    def __init__(self, path, default_name="Favourites"):
        self.path = path
        self.default_name = default_name
        self._data = None
        self._extra = {}
        self.read_only = False

    # -- file

    def _load(self, fresh=False):
        if self._data is not None and not fresh:
            return self._data
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        version = raw.get("version")
        self.read_only = isinstance(version, int) and version > _VERSION
        self._extra = dict((k, v) for k, v in raw.items()
                           if k not in KINDS and k not in ("version", "next"))
        nxt = raw.get("next") if isinstance(raw.get("next"), dict) else {}
        data = {"next": {}}
        for kind in KINDS:
            lists = raw.get(kind)
            clean = [_clean_list(l) for l in lists] if isinstance(lists, list) else []
            data[kind] = [l for l in clean if l is not None]
            used = [int(l["id"]) for l in data[kind] if l["id"].isdigit()]
            try:
                stored = int(nxt.get(kind) or 1)
            except (TypeError, ValueError):
                stored = 1
            data["next"][kind] = max([stored] + [u + 1 for u in used])
        self._data = data
        return data

    def _save(self):
        out = dict(self._extra)
        out.update({"version": _VERSION, "next": self._data["next"]})
        for kind in KINDS:
            out[kind] = self._data[kind]
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = "%s.%d-%d.tmp" % (self.path, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        for attempt in range(5):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:  # Windows: another process has the file open
                if attempt == 4:
                    raise
                time.sleep(0.1)

    def _begin(self, kind):
        """Fresh data for a change. Materialises the default list if the kind is empty."""
        data = self._load(fresh=True)
        if self.read_only:
            raise ReadOnly()
        if not data[kind]:
            data[kind].append(self._default(kind))
            data["next"][kind] += 1
        return data

    def _default(self, kind):
        return {"id": str(self._load()["next"][kind]), "name": self.default_name, "items": []}

    def _lists(self, kind):
        data = self._load()
        return data[kind] or [self._default(kind)]

    def _find(self, kind, list_id, data=None):
        lists = data[kind] if data is not None else self._lists(kind)
        for l in lists:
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
        data = self._begin(kind)
        new_id = str(data["next"][kind])
        data["next"][kind] += 1
        data[kind].append({"id": new_id, "name": name, "items": []})
        self._save()
        return new_id

    def rename(self, kind, list_id, name):
        name = (name or "").strip()
        data = self._begin(kind)
        l = self._find(kind, list_id, data)
        if l is not None and name:
            l["name"] = name
            self._save()

    def delete(self, kind, list_id):
        data = self._begin(kind)
        data[kind] = [l for l in data[kind] if l["id"] != list_id]
        self._save()

    # -- items

    def items(self, kind, list_id):
        l = self._find(kind, list_id)
        return list(l["items"]) if l is not None else []

    def add(self, kind, list_id, item):
        data = self._begin(kind)
        l = self._find(kind, list_id, data)
        if l is None or any(i.get("id") == item.get("id") for i in l["items"]):
            return False
        l["items"].append(dict(item))
        self._save()
        return True

    def remove(self, kind, list_id, item_id):
        data = self._begin(kind)
        l = self._find(kind, list_id, data)
        if l is not None:
            l["items"] = [i for i in l["items"] if i.get("id") != item_id]
            self._save()

    def move(self, kind, list_id, item_id, delta):
        data = self._begin(kind)
        l = self._find(kind, list_id, data)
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


def _clean_list(l):
    """A list with its bad items dropped, or None if the list itself is unusable."""
    if not (isinstance(l, dict) and isinstance(l.get("id"), str) and l["id"]
            and isinstance(l.get("name"), str) and isinstance(l.get("items"), list)):
        return None
    items = [i for i in l["items"] if isinstance(i, dict) and isinstance(i.get("id"), str)]
    return dict(l, items=items)
