import pytest

from vagval.core.space import check_space, install_need

MB = 1024 * 1024


def test_space():
    assert install_need(100, None) == 400 and install_need(100, 1) == 1048576
    assert check_space(1000, 400, 500) == "ok" and check_space(700, 400, 500) == "no_backup_room" and check_space(300, 400, 0) == "insufficient"


def test_install_need_is_four_times_the_download_unless_the_catalog_asks_for_more():
    assert install_need(500 * MB, None) == 2000 * MB
    assert install_need(500 * MB, 1500) == 2000 * MB  # equal: either rule gives the same
    assert install_need(500 * MB, 3000) == 3000 * MB  # the catalog's minimum wins when larger
    assert install_need(500 * MB, 100) == 2000 * MB  # ... and loses when smaller


def test_install_need_treats_a_zero_or_missing_minimum_as_no_minimum():
    assert install_need(100, 0) == 400
    assert install_need(0, None) == 0


@pytest.mark.parametrize(
    "free, install, backup, expected",
    [
        (900, 400, 500, "ok"),  # exactly enough for both
        (899, 400, 500, "no_backup_room"),  # one byte short of both
        (400, 400, 500, "no_backup_room"),  # exactly enough for the install alone
        (399, 400, 500, "insufficient"),  # one byte short of the install
        (400, 400, 0, "ok"),  # no backup to make: the install alone decides
        (399, 400, 0, "insufficient"),
        (0, 400, 500, "insufficient"),
        (0, 0, 0, "ok"),
    ],
)
def test_check_space_boundaries(free, install, backup, expected):
    assert check_space(free, install, backup) == expected
