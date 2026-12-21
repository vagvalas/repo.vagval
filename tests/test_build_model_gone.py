import importlib.util, os
from vagval.core import download, installer, manifest, space

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def test_build_modules_and_tools_are_gone():
    assert importlib.util.find_spec("vagval.core.catalog") is None
    for rel in ("tools/make_build.py", "tools/check_build.py", "builds/builds.json"):
        assert not os.path.exists(os.path.join(ROOT, rel)), rel

def test_only_backups_are_packages():
    assert manifest.KINDS == ("backup",)

def test_installer_has_no_build_install():
    for name in ("install_build", "download_path", "INSTALL_MODES", "DOWNLOAD_RETRIES"):
        assert not hasattr(installer, name), name

def test_download_keeps_only_small_fetches():
    assert not hasattr(download, "download")
    assert callable(download.fetch_bytes) and callable(download.make_opener)

def test_space_keeps_only_the_space_check():
    assert callable(space.check_space)
    for name in ("install_need", "unpack_need", "unpacked_size", "catalog_min_free_mb"):
        assert not hasattr(space, name), name

def test_wipe_lives_in_reset():
    from vagval.core.reset import ApplyReport, wipe_home
    from vagval.core.apply import ApplyReport as Reexported, apply_restore
    assert Reexported is ApplyReport and callable(wipe_home) and callable(apply_restore)
