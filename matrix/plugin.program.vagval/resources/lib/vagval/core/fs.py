"""The file layer every Kodi-visible read and write goes through.

On a device it is backed by xbmcvfs (KodiFS); LocalFS is the os/shutil version for the build tools and the
tests. Pure Python, no Kodi imports.

Contract shared by every backend:
- paths are strings; a folder's children are joined with "/" (a path that already uses "\\" keeps "\\");
- read_bytes raises OSError when the file cannot be read; so does iter_chunks, while it is being iterated;
- listdir, size and rmtree treat a path that does not exist as empty / 0 / nothing to remove.
"""

import os
import shutil
import stat
from abc import ABC, abstractmethod
from typing import Iterator, List, Tuple

CHUNK = 1 << 20  # iter_chunks' default piece: 1 MiB


def _join(base: str, rel: str) -> str:
    """base + "/"-separated rel, written the way base is (a Windows path stays backslashed)."""
    sep = "\\" if "\\" in base and "/" not in base else "/"
    return base.rstrip("/\\") + sep + rel.replace("/", sep)


class FS(ABC):
    @abstractmethod
    def exists(self, p: str) -> bool:
        """True for an existing file or folder."""

    @abstractmethod
    def isdir(self, p: str) -> bool:
        """True for an existing folder."""

    @abstractmethod
    def listdir(self, p: str) -> Tuple[List[str], List[str]]:
        """(folder names, file names) directly inside p; both empty when p is missing or not a folder."""

    @abstractmethod
    def read_bytes(self, p: str) -> bytes:
        """The whole file; raises OSError when it cannot be read."""

    @abstractmethod
    def write_bytes(self, p: str, data: bytes) -> None:
        """Write the whole file, creating its parent folders."""

    @abstractmethod
    def delete(self, p: str) -> bool:
        """Delete a file. True when it is gone afterwards (including when it was never there), False when it cannot be removed (locked, a folder)."""

    @abstractmethod
    def rmtree(self, p: str) -> List[str]:
        """Delete p and everything below it. Returns the paths that could not be removed (empty on full success)."""

    @abstractmethod
    def makedirs(self, p: str) -> None:
        """Create a folder and its parents; already existing is fine."""

    @abstractmethod
    def size(self, p: str) -> int:
        """File size in bytes; 0 when it does not exist."""

    def walk_files(self, root: str) -> List[str]:
        """Every file below root as a relative POSIX path, sorted."""
        found = []  # type: List[str]
        todo = [""]
        while todo:
            rel = todo.pop()
            dirs, files = self.listdir(_join(root, rel) if rel else root)
            prefix = rel + "/" if rel else ""
            found.extend(prefix + name for name in files)
            todo.extend(prefix + name for name in dirs)
        return sorted(found)

    def copy(self, src: str, dst: str) -> None:
        """Copy one file, creating dst's parent folders."""
        self.write_bytes(dst, self.read_bytes(src))

    def iter_chunks(self, p: str, size: int = CHUNK) -> Iterator[bytes]:
        """The file in pieces of at most size bytes, so a large file is never held whole (nothing for an empty file).

        This default yields read_bytes(p) in one piece; LocalFS and KodiFS really read it in pieces.
        """
        yield self.read_bytes(p)


def _unlink(p: str) -> bool:
    """Remove one file or symlink. True when it is gone; False when it is still there (locked, a folder, no permission).

    On Windows a read-only file gets one clear-the-flag-and-retry; elsewhere the flag is not what blocks a delete.
    """
    try:
        os.remove(p)
        return True
    except FileNotFoundError:
        return True
    except PermissionError:
        if os.name != "nt" or os.path.isdir(p):
            return False
        try:
            os.chmod(p, stat.S_IWRITE)
            os.remove(p)
            return True
        except OSError:
            return False
    except OSError:
        return False


class LocalFS(FS):
    def exists(self, p):
        return os.path.exists(p)

    def isdir(self, p):
        return os.path.isdir(p)

    def listdir(self, p):
        dirs, files = [], []
        try:
            with os.scandir(p) as entries:
                for entry in entries:
                    (dirs if entry.is_dir() else files).append(entry.name)
        except (FileNotFoundError, NotADirectoryError):
            return [], []
        return sorted(dirs), sorted(files)

    def read_bytes(self, p):
        with open(p, "rb") as fh:
            return fh.read()

    def iter_chunks(self, p, size=CHUNK):
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(size), b""):
                yield chunk

    def write_bytes(self, p, data):
        parent = os.path.dirname(p)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data)

    def delete(self, p):
        return _unlink(p)

    def rmtree(self, p):
        if os.path.islink(p) or os.path.isfile(p):
            return [] if _unlink(p) else [p]
        if not os.path.isdir(p):
            return []
        failed = []  # type: List[str]
        # Never follows a symlink: the link itself is removed, never what it points to.
        try:
            with os.scandir(p) as entries:
                children = [(e.path, e.is_dir(follow_symlinks=False)) for e in entries]
        except OSError:  # a folder that cannot be listed cannot be emptied
            return [p]
        for path, is_dir in children:
            if is_dir:
                failed.extend(self.rmtree(path))
            elif not _unlink(path):
                failed.append(path)
        if not failed:  # a folder that still holds a stuck file cannot go either, and is not worth listing
            try:
                os.rmdir(p)
            except OSError:
                failed.append(p)
        return failed

    def makedirs(self, p):
        os.makedirs(p, exist_ok=True)

    def size(self, p):
        return os.path.getsize(p) if os.path.isfile(p) else 0

    def copy(self, src, dst):
        parent = os.path.dirname(dst)
        if parent:
            os.makedirs(parent, exist_ok=True)
        shutil.copyfile(src, dst)
