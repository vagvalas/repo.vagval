"""vagval/core never imports xbmc*: the core tests (and the wizard's tools) run on a plain desktop Python."""

import ast
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(os.path.dirname(HERE), "matrix", "plugin.program.vagval", "resources", "lib")
CORE = os.path.join(LIB, "vagval", "core")

_IMPORT_ALL = r"""
import importlib, pkgutil, sys

class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0].startswith("xbmc"):
            raise ImportError("blocked: " + name)

sys.meta_path.insert(0, Block())
sys.path.insert(0, sys.argv[1])
import vagval.core
for info in pkgutil.iter_modules(vagval.core.__path__):
    importlib.import_module("vagval.core." + info.name)
leaked = sorted(name for name in sys.modules if name.startswith("xbmc"))
assert not leaked, leaked
"""


def _sources():
    for name in sorted(os.listdir(CORE)):
        if name.endswith(".py"):
            yield name, os.path.join(CORE, name)


def test_no_core_module_names_a_kodi_module():
    for name, path in _sources():
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), filename=path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported = [node.module or ""]
            else:
                continue
            assert not [m for m in imported if m.split(".")[0].startswith("xbmc")], name


def test_every_core_module_imports_without_xbmc():
    result = subprocess.run(
        [sys.executable, "-I", "-c", _IMPORT_ALL, LIB], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True
    )
    assert result.returncode == 0, result.stdout
