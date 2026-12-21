import os
from typing import Dict, List, Tuple

import pytest

from vagval.core.fs import FS, LocalFS


def test_local_fs_round_trip(tmp_path):
    fs = LocalFS()
    p = str(tmp_path / "Βαγγέλης" / "a" / "b.txt")
    fs.write_bytes(p, b"x")
    assert fs.read_bytes(p) == b"x" and fs.walk_files(str(tmp_path)) == ["Βαγγέλης/a/b.txt"]
    assert fs.rmtree(str(tmp_path / "Βαγγέλης")) == [] and not fs.exists(p)


def test_fs_is_abstract():
    with pytest.raises(TypeError):
        FS()  # type: ignore[abstract]


def test_write_overwrites_and_creates_parents(tmp_path):
    fs = LocalFS()
    p = str(tmp_path / "x" / "y" / "z.bin")
    fs.write_bytes(p, b"one")
    fs.write_bytes(p, b"second")
    assert fs.read_bytes(p) == b"second"
    assert fs.isdir(str(tmp_path / "x" / "y")) and not fs.isdir(p)


def test_read_bytes_raises_for_missing_file(tmp_path):
    with pytest.raises(OSError):
        LocalFS().read_bytes(str(tmp_path / "missing"))


def test_listdir_splits_dirs_and_files_sorted(tmp_path):
    fs = LocalFS()
    fs.write_bytes(str(tmp_path / "b.txt"), b"")
    fs.write_bytes(str(tmp_path / "a.txt"), b"")
    fs.makedirs(str(tmp_path / "zdir"))
    fs.makedirs(str(tmp_path / "adir"))
    assert fs.listdir(str(tmp_path)) == (["adir", "zdir"], ["a.txt", "b.txt"])


def test_listdir_of_missing_or_non_directory_is_empty(tmp_path):
    fs = LocalFS()
    fs.write_bytes(str(tmp_path / "f"), b"x")
    assert fs.listdir(str(tmp_path / "missing")) == ([], [])
    assert fs.listdir(str(tmp_path / "f")) == ([], [])


def test_walk_files_is_relative_posix_and_sorted(tmp_path):
    fs = LocalFS()
    for rel in ("z.txt", "a/b/c.txt", "a/a.txt", "a.txt"):
        fs.write_bytes(os.path.join(str(tmp_path), *rel.split("/")), b"x")
    fs.makedirs(str(tmp_path / "empty"))
    assert fs.walk_files(str(tmp_path)) == sorted(["z.txt", "a/b/c.txt", "a/a.txt", "a.txt"])
    assert fs.walk_files(str(tmp_path / "missing")) == []


def test_size_and_exists(tmp_path):
    fs = LocalFS()
    p = str(tmp_path / "f")
    assert not fs.exists(p) and fs.size(p) == 0
    fs.write_bytes(p, b"12345")
    assert fs.exists(p) and fs.size(p) == 5


def test_makedirs_is_idempotent(tmp_path):
    fs = LocalFS()
    p = str(tmp_path / "a" / "b")
    fs.makedirs(p)
    fs.makedirs(p)
    assert fs.isdir(p)


def test_copy_creates_parents_and_keeps_bytes(tmp_path):
    fs = LocalFS()
    src = str(tmp_path / "src.bin")
    dst = str(tmp_path / "deep" / "er" / "dst.bin")
    fs.write_bytes(src, bytes(range(256)))
    fs.copy(src, dst)
    assert fs.read_bytes(dst) == bytes(range(256)) and fs.exists(src)


def test_delete_returns_true_when_the_file_is_gone(tmp_path):
    fs = LocalFS()
    p = str(tmp_path / "f")
    fs.write_bytes(p, b"x")
    assert fs.delete(p) is True and not fs.exists(p)
    assert fs.delete(p) is True  # already gone


def test_delete_returns_false_when_it_cannot(tmp_path, monkeypatch):
    fs = LocalFS()
    p = str(tmp_path / "locked")
    fs.write_bytes(p, b"x")

    def locked(path, *args, **kwargs):
        raise PermissionError(13, "locked", path)

    monkeypatch.setattr(os, "remove", locked)
    assert fs.delete(p) is False
    monkeypatch.undo()
    assert fs.exists(p)


def test_delete_returns_false_for_a_directory(tmp_path):
    fs = LocalFS()
    fs.makedirs(str(tmp_path / "d"))
    assert fs.delete(str(tmp_path / "d")) is False and fs.isdir(str(tmp_path / "d"))


def test_rmtree_reports_what_it_could_not_remove(tmp_path, monkeypatch):
    fs = LocalFS()
    root = tmp_path / "tree"
    for rel in ("keep/locked.db", "keep/free.txt", "gone/a.txt", "top.txt"):
        fs.write_bytes(str(root / rel), b"x")
    locked = str(root / "keep" / "locked.db")
    real_remove = os.remove

    def remove(path, *args, **kwargs):
        if path == locked:
            raise PermissionError(13, "locked", path)
        return real_remove(path, *args, **kwargs)

    monkeypatch.setattr(os, "remove", remove)
    assert fs.rmtree(str(root)) == [locked]
    monkeypatch.undo()
    assert fs.walk_files(str(root)) == ["keep/locked.db"]  # everything else is gone


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs POSIX permissions")
def test_rmtree_reports_a_folder_it_cannot_list(tmp_path):
    fs = LocalFS()
    sealed = tmp_path / "tree" / "sealed"
    fs.write_bytes(str(sealed / "f.txt"), b"x")
    fs.write_bytes(str(tmp_path / "tree" / "free.txt"), b"x")
    os.chmod(str(sealed), 0)
    try:
        assert fs.rmtree(str(tmp_path / "tree")) == [str(sealed)]
    finally:
        os.chmod(str(sealed), 0o755)
    assert fs.walk_files(str(tmp_path / "tree")) == ["sealed/f.txt"]


def test_rmtree_of_missing_path_is_a_no_op(tmp_path):
    assert LocalFS().rmtree(str(tmp_path / "missing")) == []


def test_rmtree_does_not_follow_symlinks(tmp_path):
    fs = LocalFS()
    outside = tmp_path / "outside"
    fs.write_bytes(str(outside / "precious.txt"), b"x")
    tree = tmp_path / "tree"
    fs.makedirs(str(tree))
    try:
        os.symlink(str(outside), str(tree / "link"), target_is_directory=True)
    except (OSError, NotImplementedError, AttributeError):
        pytest.skip("symlinks not available")
    assert fs.rmtree(str(tree)) == []
    assert not fs.exists(str(tree)) and fs.read_bytes(str(outside / "precious.txt")) == b"x"


class MemFS(FS):
    """A dict-backed FS: proves walk_files() and copy() only need the abstract methods."""

    def __init__(self, files: Dict[str, bytes]):
        self.files = dict(files)

    def _children(self, p: str) -> Tuple[List[str], List[str]]:
        prefix = p.rstrip("/") + "/"
        dirs, files = set(), []
        for name in self.files:
            if name.startswith(prefix):
                head, sep, _ = name[len(prefix):].partition("/")
                (dirs.add(head) if sep else files.append(head))
        return sorted(dirs), sorted(files)

    def exists(self, p):
        return p in self.files or self.isdir(p)

    def isdir(self, p):
        return any(n.startswith(p.rstrip("/") + "/") for n in self.files)

    def listdir(self, p):
        return self._children(p)

    def read_bytes(self, p):
        return self.files[p]

    def write_bytes(self, p, data):
        self.files[p] = bytes(data)

    def delete(self, p):
        self.files.pop(p, None)
        return True

    def rmtree(self, p):
        for n in [n for n in self.files if n.startswith(p.rstrip("/") + "/")]:
            del self.files[n]
        return []

    def makedirs(self, p):
        pass

    def size(self, p):
        return len(self.files.get(p, b""))


def test_walk_files_and_copy_work_on_any_backend():
    fs = MemFS({"root/b.txt": b"b", "root/sub/a.txt": b"a", "other/x": b"x"})
    assert fs.walk_files("root") == ["b.txt", "sub/a.txt"]
    assert fs.walk_files("root/") == ["b.txt", "sub/a.txt"]
    fs.copy("root/b.txt", "copy/b.txt")
    assert fs.read_bytes("copy/b.txt") == b"b"


def test_iter_chunks_of_any_backend_yields_the_whole_file_once():
    fs = MemFS({"root/a.bin": b"abc" * 1000})
    assert list(fs.iter_chunks("root/a.bin")) == [b"abc" * 1000]
    assert list(fs.iter_chunks("root/a.bin", 10)) == [b"abc" * 1000]


def test_local_iter_chunks_reads_in_pieces(tmp_path):
    p = str(tmp_path / "big.bin")
    data = bytes(range(256)) * 41  # 10496 bytes
    LocalFS().write_bytes(p, data)
    chunks = list(LocalFS().iter_chunks(p, 4096))
    assert [len(c) for c in chunks] == [4096, 4096, 2304] and b"".join(chunks) == data
    LocalFS().write_bytes(str(tmp_path / "empty.bin"), b"")
    assert list(LocalFS().iter_chunks(str(tmp_path / "empty.bin"), 4096)) == []


def test_local_iter_chunks_of_a_missing_file_raises(tmp_path):
    with pytest.raises(OSError):
        list(LocalFS().iter_chunks(str(tmp_path / "missing")))
