# -*- coding: utf-8 -*-
"""Family profiles: up to 9, each with its own provider login, filter and optional PIN.

Stored in the add-on's data folder as profiles.json (on this device only):
  {"version": 1, "next": 3, "last": "1",
   "profiles": [{"id": "1", "name": "...", "server": "...", "username": "...",
                 "password": "...", "fmt": "ts", "filter": "", "hide_adult": true,
                 "pin": {"salt": "...", "hash": "..."} | null}]}
The PIN is kept as a salted PBKDF2 hash. Pure Python.
"""
import hashlib
import hmac
import json
import os
import re
import threading

from . import xtream

MAX_PROFILES = 9
_VERSION = 1
_ROUNDS = 20000
_FIELDS = ("name", "server", "username", "password", "fmt", "filter", "hide_adult")


class TooMany(Exception):
    pass


def _hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt),
                               _ROUNDS).hex()


def _clean(p):
    if not (isinstance(p, dict) and isinstance(p.get("id"), str) and p["id"]
            and isinstance(p.get("name"), str)):
        return None
    pin = p.get("pin")
    if not (isinstance(pin, dict) and isinstance(pin.get("salt"), str)
            and isinstance(pin.get("hash"), str)):
        pin = None
    return {
        "id": p["id"], "name": p["name"],
        "server": str(p.get("server") or ""), "username": str(p.get("username") or ""),
        "password": str(p.get("password") or ""),
        "fmt": "m3u8" if p.get("fmt") == "m3u8" else "ts",
        "filter": str(p.get("filter") or ""),
        "hide_adult": p.get("hide_adult") is not False,
        "pin": pin,
    }


class ProfileStore(object):
    def __init__(self, path):
        self.path = path
        self._data = None
        self.read_only = False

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
        profiles = [_clean(p) for p in raw.get("profiles") or [] ] if isinstance(
            raw.get("profiles"), list) else []
        profiles = [p for p in profiles if p is not None]
        used = [int(p["id"]) for p in profiles if p["id"].isdigit()]
        try:  # never hand out the id of a leftover profiles/<id> folder (lists, views)
            folder = os.path.join(os.path.dirname(self.path), "profiles")
            used += [int(n) for n in os.listdir(folder) if n.isdigit()]
        except OSError:
            pass
        try:
            nxt = int(raw.get("next") or 1)
        except (TypeError, ValueError):
            nxt = 1
        self._data = {"profiles": profiles, "next": max([nxt] + [u + 1 for u in used]),
                      "last": raw.get("last") if isinstance(raw.get("last"), str) else None,
                      "extra": dict((k, v) for k, v in raw.items()
                                    if k not in ("version", "next", "last", "profiles"))}
        return self._data

    def _begin(self):
        data = self._load(fresh=True)
        if self.read_only:
            raise ValueError("profiles saved by a newer Val TV")
        return data

    def _save(self):
        data = self._data
        out = dict(data["extra"])
        out.update({"version": _VERSION, "next": data["next"], "last": data["last"],
                    "profiles": data["profiles"]})
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = "%s.%d-%d.tmp" % (self.path, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, self.path)

    def _find(self, pid, data=None):
        for p in (data or self._load())["profiles"]:
            if p["id"] == pid:
                return p
        return None

    # -- reading

    def profiles(self):
        return [dict(p) for p in self._load()["profiles"]]

    def get(self, pid):
        p = self._find(pid)
        return dict(p) if p is not None else None

    def has_pin(self, pid):
        p = self._find(pid)
        return bool(p and p["pin"])

    def check_pin(self, pid, pin):
        p = self._find(pid)
        if p is None:
            return False
        if not p["pin"]:
            return True
        return hmac.compare_digest(_hash(pin or "", p["pin"]["salt"]), p["pin"]["hash"])

    def last(self):
        data = self._load()
        if data["last"] and self._find(data["last"]):
            return data["last"]
        return data["profiles"][0]["id"] if data["profiles"] else None

    # -- changes

    def create(self, name, server, username, password, fmt="ts", filter="", hide_adult=True,
               pid=None):
        name = (name or "").strip()
        if not name:
            raise ValueError("empty profile name")
        data = self._begin()
        if len(data["profiles"]) >= MAX_PROFILES:
            raise TooMany()
        if pid is None or self._find(pid, data) is not None:
            pid = str(data["next"])
        data["next"] = max(data["next"], int(pid) + 1 if pid.isdigit() else 0)
        data["profiles"].append(_clean({
            "id": pid, "name": name, "server": server, "username": username,
            "password": password, "fmt": fmt, "filter": filter, "hide_adult": hide_adult}))
        self._save()
        return pid

    def update(self, pid, **fields):
        unknown = set(fields) - set(_FIELDS)
        if unknown:
            raise ValueError("unknown profile fields: %s" % ", ".join(sorted(unknown)))
        if "name" in fields and not (fields["name"] or "").strip():
            raise ValueError("empty profile name")
        data = self._begin()
        p = self._find(pid, data)
        if p is None:
            return
        p.update(fields)
        p.update(_clean(p))
        self._save()

    def delete(self, pid):
        data = self._begin()
        data["profiles"] = [p for p in data["profiles"] if p["id"] != pid]
        if data["last"] == pid:
            data["last"] = None
        self._save()

    def set_pin(self, pid, pin):
        if pin is not None and not re.match(r"^\d{4}$", pin):
            raise ValueError("the PIN must be 4 digits")
        data = self._begin()
        p = self._find(pid, data)
        if p is None:
            return
        if pin is None:
            p["pin"] = None
        else:
            salt = os.urandom(16).hex()
            p["pin"] = {"salt": salt, "hash": _hash(pin, salt)}
        self._save()

    def set_last(self, pid):
        data = self._load(fresh=True)
        if self.read_only:
            return  # best effort: a newer file is left alone
        if self._find(pid, data) is not None and data["last"] != pid:
            data["last"] = pid
            self._save()

    def migrate(self, settings, default_name, pid=None):
        """Turn a 1.1.x login (from the old settings) into the first profile, once. ``pid`` is
        the id whose folder already holds the moved lists and views."""
        data = self._load(fresh=True)
        if data["profiles"] or self.read_only or os.path.exists(self.path):
            return None
        try:
            creds = xtream.Credentials(settings.get("server", ""), settings.get("username", ""),
                                       settings.get("password", ""))
        except xtream.XtreamError:
            return None
        if not creds.complete():
            return None
        return self.create(creds.username or default_name, creds.base,
                           creds.username, creds.password,
                           fmt="m3u8" if settings.get("stream_format") == "1" else "ts",
                           filter=settings.get("category_filter", "") or "",
                           hide_adult=settings.get("hide_adult") != "false", pid=pid)
