import pytest

from vagval.core.space import check_space


def test_space():
    assert check_space(1000, 400, 500) == "ok"
    assert check_space(700, 400, 500) == "no_backup_room"
    assert check_space(300, 400, 0) == "insufficient"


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
