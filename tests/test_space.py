import zipfile

import pytest

from vagval.core.space import catalog_min_free_mb, check_space, install_need, unpack_need, unpacked_size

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


def test_catalog_min_free_mb_is_the_download_and_two_unpacked_copies_plus_50_mb():
    assert catalog_min_free_mb(10 * MB, 100 * MB) == 210 + 50
    assert catalog_min_free_mb(1, 0) == 1 + 50  # rounded up to whole MB
    assert catalog_min_free_mb(MB, MB // 2) == 2 + 50


def test_unpack_need_is_the_staging_copy_and_the_home_copy():
    assert unpack_need(300 * MB) == 600 * MB and unpack_need(0) == 0


def test_unpacked_size_sums_the_members(tmp_path):
    path = str(tmp_path / "z.zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.bin", b"\0" * 5000)
        zf.writestr("dir/", b"")
        zf.writestr("dir/b.txt", b"hello")
    assert unpacked_size(path) == 5005


@pytest.mark.parametrize("content", [None, b"not a zip"])
def test_unpacked_size_of_something_that_is_not_a_zip_is_none(tmp_path, content):
    path = tmp_path / "z.zip"
    if content is not None:
        path.write_bytes(content)
    assert unpacked_size(str(path)) is None
