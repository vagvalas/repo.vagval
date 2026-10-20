"""Fake xbmcvfs on top of the real disk, recording writes so a test can see that code wrote through it.

Strict on purpose where Kodi is picky: exists() is True for a file only when the path has no trailing separator,
and for a folder only when it has one; File.write() fails when the parent folder is missing.
"""

import os
import shutil

from fakestate import STATE

_SPECIAL = "special://"


def translatePath(path):
    if not path.startswith(_SPECIAL):
        return path
    name, _, tail = path[len(_SPECIAL):].partition("/")
    base = {
        "home": STATE.home,
        "temp": STATE.temp,
        "logpath": STATE.logpath,
        "profile": os.path.join(STATE.home, "userdata"),
        "masterprofile": os.path.join(STATE.home, "userdata"),
    }.get(name)
    if base is None:
        return path
    parts = [part for part in tail.split("/") if part]
    out = os.path.join(base, *parts) if parts else base
    return out.rstrip(os.sep) + os.sep if path.endswith("/") else out


def _real(path):
    return translatePath(str(path))


def exists(path):
    real = _real(path)
    if real.endswith(("/", "\\")):
        return os.path.isdir(real)
    return os.path.isfile(real)


def delete(file):
    if str(file) in STATE.undeletable or _real(file) in STATE.undeletable:
        return False
    try:
        os.remove(_real(file))  # a symlink is removed itself, whatever it points to
    except OSError:
        return False
    return True


def mkdir(path):
    try:
        os.mkdir(_real(path))
    except OSError:
        return False
    return True


def mkdirs(path):
    if not STATE.mkdirs_ok:
        return False
    try:
        os.makedirs(_real(path), exist_ok=True)
    except OSError:
        return False
    return True


def rmdir(path, force=False):
    STATE.rmdirs.append((path, force))
    if not STATE.rmdir_ok:
        return False
    real = _real(path)
    try:
        if force:
            shutil.rmtree(real)
        else:
            os.rmdir(real)
    except OSError:
        return False
    return True


def listdir(path):
    """(dirs, files) names, a symlink to a folder counting as a folder; in reverse order so callers must sort."""
    dirs, files = [], []
    try:
        with os.scandir(_real(path)) as entries:
            for entry in entries:
                (dirs if entry.is_dir() else files).append(entry.name)
    except OSError:
        return [], []
    return sorted(dirs, reverse=True), sorted(files, reverse=True)


def copy(source, destination):
    try:
        shutil.copyfile(_real(source), _real(destination))
    except OSError:
        return False
    return True


def rename(file, newFileName):
    try:
        os.rename(_real(file), _real(newFileName))
    except OSError:
        return False
    return True


class File:
    def __init__(self, filepath, mode="r"):
        self._path = filepath
        self._writing = mode.startswith("w")
        try:
            self._handle = open(_real(filepath), "wb" if self._writing else "rb")
        except OSError:
            self._handle = None

    def readBytes(self, numBytes=0):
        if self._handle is None or self._writing:
            return bytearray()
        data = self._handle.read(numBytes) if numBytes else self._handle.read()
        return bytearray(data[: len(data) // 2] if STATE.short_read else data)

    def read(self, numBytes=0):
        return self.readBytes(numBytes).decode("utf-8", "replace")

    def write(self, buffer):
        STATE.vfs_writes.append(self._path)
        if self._handle is None or not self._writing or not STATE.write_ok:
            return False
        data = buffer.encode("utf-8") if isinstance(buffer, str) else bytes(buffer)
        self._handle.write(data[: len(data) // 2] if STATE.short_write else data)
        return True

    def size(self):
        if self._handle is None:
            return 0
        return os.fstat(self._handle.fileno()).st_size

    def close(self):
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Stat:
    def __init__(self, path):
        try:
            self._stat = os.stat(_real(path))
        except OSError:
            self._stat = None

    def st_size(self):
        return self._stat.st_size if self._stat else 0

    def st_mtime(self):
        return int(self._stat.st_mtime) if self._stat else 0
