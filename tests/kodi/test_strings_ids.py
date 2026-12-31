"""The S ids of the UI layer are exactly the strings of strings.po, and every one of them is used."""

import os
import sys
from glob import glob

from vagval.kodi.ui import S

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_strings import ADDON, EN, po  # noqa: E402

KODI_DIR = os.path.join(ADDON, "resources", "lib", "vagval", "kodi")


def test_every_s_id_is_in_strings_po():
    ids = {v for k, v in vars(S).items() if k.isupper()}
    assert ids == set(po(EN)) and S.FULL_RESET == 30202 and S.DNS_AGAIN == 30294 and S.CONTINUE == 30300
    assert S.HELPERS == 30309 and S.RETRY_FAILED_BUTTON == 30322


def test_every_string_is_used():
    code = "".join(open(p, encoding="utf-8").read() for p in glob(os.path.join(KODI_DIR, "*.py")))
    used = {v for k, v in vars(S).items() if k.isupper() and ("S." + k) in code} | {30001, 30006, 30330, 30333}  # settings.xml
    assert used == set(po(EN))
