from hub_fakes import *  # noqa: F401,F403  (path setup)
from hublib.kodiversion import compare, at_least, in_range, overlap

def test_compare_orders_like_kodi():
    assert compare("6.12.10", "6.12.9") == 1
    assert compare("4.0.50", "4.0.9") == 1
    assert compare("3.0.0~beta8", "3.0.0") == -1
    assert compare("3.0.0~beta8", "3.0.0~beta7") == 1
    assert compare("2.25.1+matrix.1", "2.25.1") == 1
    assert compare("21.90.902", "21.90.0") == 1
    assert compare("1.0.45", "1.0.45") == 0

def test_at_least_and_in_range():
    assert at_least("2.19.1", None)
    assert at_least("2.31.0", "2.19.1")
    assert not at_least("5.1.157", "5.1.210")
    assert in_range("21.3.0", "20.90.0", "21.89.99")
    assert not in_range("21.90.902", "20.90.0", "21.89.99")
    assert in_range("21.90.902", "21.90.0", None)

def test_overlap():
    assert overlap("19.8.0", "20.89.0", "20.90.0", "21.89.99") is None
    assert overlap(None, None, "20.90.0", "21.89.99") == ("20.90.0", "21.89.99")
    assert overlap("20.9.1", None, "19.90.0", "20.89.99") == ("20.9.1", "20.89.99")
    assert overlap("21.90.901", None, "21.90.0", None) == ("21.90.901", None)


def test_only_ascii_digits_are_digits():
    # "²" passes str.isdigit() but int() rejects it; "٣" (Arabic-Indic three) int()s to 3.
    assert compare("1.\u00b2", "1.0") == compare("1.a", "1.0")
    assert compare("1.\u0663", "1.3") != 0
    assert compare("\u00b2:1.0", "1.0") != 0  # not an epoch
    assert at_least("1.\u00b2", "1.0")
