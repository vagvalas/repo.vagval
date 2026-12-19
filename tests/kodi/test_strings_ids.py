"""The S ids of the UI layer are exactly the strings of strings.po."""

import os
import sys

from vagval.kodi.ui import S

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_strings import EN, po  # noqa: E402


def test_every_s_id_is_in_strings_po():
    ids = {v for k, v in vars(S).items() if k.isupper()}
    assert ids == set(po(EN)) and S.FULL_RESET == 30202 and S.DNS_AGAIN == 30294 and S.INSTALLED_LIST == 30273
    assert S.CONFIRM_ON_TOP_REPLACES == 30274
