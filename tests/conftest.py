import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIB = os.path.join(ROOT, "matrix", "plugin.program.vagval", "resources", "lib")

for path in (HERE, LIB):
    if path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)
