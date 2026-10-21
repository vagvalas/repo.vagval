"""Tests for the owner's command-line tools in tools/. Each tool is loaded from its file, so no tools/ on sys.path."""

import hashlib
import importlib.util
import io
import json
import os
import shutil
import ssl
import subprocess
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest
from helpers import good_build_members, make_profile, write_zip

from vagval.core.catalog import parse_catalog
from vagval.core.manifest import load_manifest
from vagval.core.package import sha256_file

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
KEEPMAP_PATH = os.path.join(ROOT, "builds", "keepmap.json")


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(TOOLS, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_build = load_tool("make_build")
check_build = load_tool("check_build")
real_fetch_to = check_build.fetch_to  # the autouse guard below replaces check_build.fetch_to for every test


@pytest.fixture(autouse=True)
def no_real_subprocess(monkeypatch):
    """No test may run gh or git for real: a test that wants subprocess.run replaces this guard."""

    def refuse(*args, **kwargs):
        raise AssertionError("subprocess.run called unexpectedly: %r" % (args,))

    monkeypatch.setattr(subprocess, "run", refuse)


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """No test may download anything: a test that wants fetch_to (or urlopen) replaces this guard."""

    def refuse(*args, **kwargs):
        raise AssertionError("network used unexpectedly: %r" % (args,))

    monkeypatch.setattr(check_build, "fetch_to", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


# ---- the build maker ---------------------------------------------------------------------------------


def maker_args(tmp_path, *extra, **override):
    """argv for a valid maker run over a fake profile (made on first use).

    override replaces an option's value (version=... for "--version"); a value of None drops the option.
    """
    home = str(tmp_path / "h")
    if not os.path.exists(home):  # a test may call this again for the same tmp_path
        make_profile(tmp_path / "h")
    options = {
        "--profile": home,
        "--build": "main",
        "--version": "2.0.0",
        "--kodi": "21",
        "--name": "VagVal Main",
        "--out": str(tmp_path / "dist"),
        "--catalog": str(tmp_path / "builds.json"),
        "--keepmap": KEEPMAP_PATH,
    }
    for key, value in override.items():
        options["--" + key] = value
    argv = []
    for key, value in options.items():
        if value is not None:
            argv += [key, value]
    return argv + list(extra)


def args_without_scrub(tmp_path, **override):
    return maker_args(tmp_path, **override)


def read_catalog(path):
    entries, errors = parse_catalog(Path(path).read_bytes())
    assert errors == []
    return entries


def test_maker_writes_zip_and_catalog(tmp_path, capsys):
    home = make_profile(tmp_path / "h")
    cat = tmp_path / "builds.json"
    rc = make_build.main(
        [
            "--profile", home,
            "--build", "main",
            "--version", "2.0.0",
            "--kodi", "21",
            "--name", "VagVal Main",
            "--out", str(tmp_path / "dist"),
            "--catalog", str(cat),
            "--keepmap", KEEPMAP_PATH,
            "--scrub",
        ]
    )
    assert rc == 0 and (tmp_path / "dist" / "main-2.0.0.zip").exists()
    e = parse_catalog(cat.read_bytes())[0][0]
    assert (e.kodi_min, e.kodi_max, e.skin) == ("21.0.0", "21.89.99", "skin.estuary") and e.url.endswith(
        "/build-main-2.0.0/main-2.0.0.zip"
    )
    assert "lookandfeel.skin = skin.estuary" in capsys.readouterr().out


def test_maker_refuses_credentials(tmp_path):
    assert make_build.main(args_without_scrub(tmp_path)) == 2


def test_maker_credentials_listed_and_nothing_written(tmp_path, capsys):
    out = tmp_path / "dist"
    cat = tmp_path / "builds.json"
    assert make_build.main(args_without_scrub(tmp_path)) == 2
    err = capsys.readouterr().err
    assert "plugin.video.seren:trakt.auth" in err and "plugin.video.fenlight:rd.token" in err
    assert "--scrub" in err
    assert not out.exists() and not cat.exists()


def suspect_args(tmp_path, *extra):
    argv = maker_args(tmp_path, "--scrub", *extra)
    home = str(tmp_path / "h")
    settings = os.path.join(home, "userdata", "addon_data", "plugin.video.themoviedb.helper", "settings.xml")
    os.makedirs(os.path.dirname(settings))
    with open(settings, "wb") as fh:
        fh.write(b'<settings version="2"><setting id="trakt_token">tk-123-secret</setting></settings>')
    with open(os.path.join(home, "userdata", "sources.xml"), "wb") as fh:
        fh.write(b"<sources><path>smb://vag:pa55word@nas/films/</path></sources>")
    return argv


def test_maker_refuses_suspect_logins_with_exit_2_and_never_prints_their_values(tmp_path, capsys):
    assert make_build.main(suspect_args(tmp_path)) == 2
    err = capsys.readouterr().err
    assert "  plugin.video.themoviedb.helper:trakt_token" in err
    assert "  userdata/sources.xml: has an address with a user name and password in it" in err
    assert "tk-123-secret" not in err and "pa55word" not in err
    assert "--scrub only blanks" in err and "--allow-suspect" in err
    assert not (tmp_path / "dist").exists() and not (tmp_path / "builds.json").exists()


def test_maker_allow_suspect_ships_them_and_lists_them(tmp_path, capsys):
    assert make_build.main(suspect_args(tmp_path, "--allow-suspect")) == 0
    out = capsys.readouterr().out
    assert "plugin.video.themoviedb.helper:trakt_token" in out and "tk-123-secret" not in out
    assert (tmp_path / "dist" / "main-2.0.0.zip").exists() and read_catalog(tmp_path / "builds.json")


def test_maker_scrub_removes_logins_and_says_so(tmp_path, capsys):
    assert make_build.main(maker_args(tmp_path, "--scrub")) == 0
    out = capsys.readouterr().out
    assert "plugin.video.seren:trakt.auth" in out  # what was removed is shown
    with zipfile.ZipFile(str(tmp_path / "dist" / "main-2.0.0.zip")) as zf:
        seren = zf.read("userdata/addon_data/plugin.video.seren/settings.xml")
    assert b">T<" not in seren


def test_maker_catalog_entry_matches_the_zip_and_the_options(tmp_path):
    argv = maker_args(
        tmp_path,
        "--scrub",
        "--description", "All-rounder",
        "--builder", "someone",
        "--preview", "https://example.com/p.png",
        "--changelog", "First cut",
    )
    assert make_build.main(argv) == 0
    zip_path = str(tmp_path / "dist" / "main-2.0.0.zip")
    (e,) = read_catalog(tmp_path / "builds.json")
    assert (e.id, e.version, e.name, e.builder) == ("main", "2.0.0", "VagVal Main", "someone")
    assert (e.description, e.preview, e.changelog) == ("All-rounder", "https://example.com/p.png", "First cut")
    assert e.size == os.path.getsize(zip_path)
    with open(zip_path, "rb") as fh:
        assert e.sha256 == hashlib.sha256(fh.read()).hexdigest()
    with zipfile.ZipFile(zip_path) as zf:
        manifest = load_manifest(zf.read("build.json"))
    assert (manifest.id, manifest.version, manifest.name) == ("main", "2.0.0", "VagVal Main")
    assert e.skin == manifest.skin


def test_maker_sets_min_free_mb_from_the_unpacked_size(tmp_path):
    home = make_profile(tmp_path / "h")
    big = os.path.join(home, "addons", "plugin.video.seren", "resources", "zeros.bin")
    os.makedirs(os.path.dirname(big))
    with open(big, "wb") as fh:
        fh.write(b"\0" * (30 * 1024 * 1024))  # unpacks to 30 MB from a zip of a few dozen KB
    assert make_build.main(maker_args(tmp_path, "--scrub")) == 0
    zip_path = str(tmp_path / "dist" / "main-2.0.0.zip")
    with zipfile.ZipFile(zip_path) as zf:
        unpacked = sum(info.file_size for info in zf.infolist())
    (e,) = read_catalog(tmp_path / "builds.json")
    mib = 1024 * 1024
    assert e.min_free_mb == -(-(e.size + 2 * unpacked) // mib) + 50 and e.min_free_mb >= 110


def test_maker_defaults(tmp_path, monkeypatch):
    """Without --builder, --out, --catalog and --keepmap the documented defaults apply."""
    home = make_profile(tmp_path / "h")
    (tmp_path / "builds").mkdir()
    (tmp_path / "builds" / "keepmap.json").write_bytes(Path(KEEPMAP_PATH).read_bytes())
    monkeypatch.chdir(tmp_path)
    argv = ["--profile", home, "--build", "main", "--version", "2.0.0", "--kodi", "21", "--name", "N", "--scrub"]
    assert make_build.main(argv) == 0
    assert (tmp_path / "dist" / "main-2.0.0.zip").exists()
    (e,) = read_catalog(tmp_path / "builds" / "builds.json")
    assert (e.builder, e.description, e.preview, e.changelog) == ("vagvalas", "", "", "")


@pytest.mark.parametrize(
    "kodi, expected",
    [("20", ("20.0.0", "20.89.99")), ("21", ("21.0.0", "21.89.99")), ("22", ("21.90.0", "22.89.99"))],
)
def test_maker_kodi_ranges(tmp_path, kodi, expected):
    assert make_build.main(maker_args(tmp_path, "--scrub", kodi=kodi)) == 0
    (e,) = read_catalog(tmp_path / "builds.json")
    assert (e.kodi_min, e.kodi_max) == expected


def test_maker_upsert_keeps_other_entries_and_replaces_same_version(tmp_path):
    cat = tmp_path / "builds.json"
    assert make_build.main(maker_args(tmp_path, "--scrub", version="1.0.0")) == 0
    assert make_build.main(maker_args(tmp_path, "--scrub", version="2.0.0", name="First")) == 0
    assert make_build.main(maker_args(tmp_path, "--scrub", version="2.0.0", name="Renamed")) == 0
    got = [(e.version, e.name) for e in read_catalog(cat)]
    assert got == [("1.0.0", "VagVal Main"), ("2.0.0", "Renamed")]


# -- validation of the options (controller ruling R14) ---


@pytest.mark.parametrize(
    "build_id",
    [
        "", "Main", "-main", ".main", "_main", "ma in", "ma/in", "../x", "main\n", "maιn", "a" * 65, "main!",
    ],
)
def test_maker_rejects_bad_build_id(tmp_path, capsys, build_id):
    assert make_build.main(maker_args(tmp_path, "--scrub", build=build_id)) == 3
    assert "--build" in capsys.readouterr().err
    assert not (tmp_path / "dist").exists() and not (tmp_path / "builds.json").exists()


@pytest.mark.parametrize("build_id", ["m", "0", "main", "a.b-c_d", "x" * 64, "9lives"])
def test_maker_accepts_good_build_id(tmp_path, build_id):
    assert make_build.main(maker_args(tmp_path, "--scrub", build=build_id)) == 0
    assert (tmp_path / "dist" / ("%s-2.0.0.zip" % build_id)).exists()


@pytest.mark.parametrize(
    "version",
    ["", "v2", "2.", ".2", "1..2", "1.2.3.4.5", "1.0-beta", "2.0.0\n", "1.0.0 ", "-1", "1.a", "../1"],
)
def test_maker_rejects_bad_version(tmp_path, capsys, version):
    assert make_build.main(maker_args(tmp_path, "--scrub", version=version)) == 3
    assert "--version" in capsys.readouterr().err
    assert not (tmp_path / "dist").exists() and not (tmp_path / "builds.json").exists()


@pytest.mark.parametrize("version", ["2", "2.0", "2.0.0", "1.2.3.4", "10.20.30.40"])
def test_maker_accepts_good_version(tmp_path, version):
    assert make_build.main(maker_args(tmp_path, "--scrub", version=version)) == 0
    assert (tmp_path / "dist" / ("main-%s.zip" % version)).exists()


@pytest.mark.parametrize("option", ["name", "builder"])
@pytest.mark.parametrize("value", ["", "   "])
def test_maker_rejects_blank_name_and_builder(tmp_path, capsys, option, value):
    """The catalog would hold an entry its own parser rejects."""
    assert make_build.main(maker_args(tmp_path, "--scrub", **{option: value})) == 3
    assert "--" + option in capsys.readouterr().err
    assert not (tmp_path / "builds.json").exists()


@pytest.mark.parametrize("kodi", ["19", "23", "x"])
def test_maker_rejects_unknown_kodi(tmp_path, kodi):
    assert make_build.main(maker_args(tmp_path, "--scrub", kodi=kodi)) == 3
    assert not (tmp_path / "builds.json").exists()


@pytest.mark.parametrize("missing", ["profile", "build", "version", "kodi", "name"])
def test_maker_requires_the_required_options(tmp_path, capsys, missing):
    """A usage error is exit 3, never 2, which only ever means "credentials found"."""
    assert make_build.main(maker_args(tmp_path, "--scrub", **{missing: None})) == 3
    assert "--" + missing in capsys.readouterr().err


# -- other failures: exit 3, and nothing is overwritten ---


def test_maker_missing_profile_folder(tmp_path, capsys):
    assert make_build.main(maker_args(tmp_path, "--scrub", profile=str(tmp_path / "nope"))) == 3
    assert "profile" in capsys.readouterr().err
    assert not (tmp_path / "dist").exists() and not (tmp_path / "builds.json").exists()


def test_maker_missing_or_bad_keepmap(tmp_path, capsys):
    assert make_build.main(maker_args(tmp_path, "--scrub", keepmap=str(tmp_path / "nope.json"))) == 3
    assert "keepmap" in capsys.readouterr().err
    bad = tmp_path / "bad.json"
    bad.write_bytes(b"not json")
    assert make_build.main(maker_args(tmp_path, "--scrub", keepmap=str(bad))) == 3
    assert "keepmap" in capsys.readouterr().err
    assert not (tmp_path / "builds.json").exists()


def test_maker_refuses_to_overwrite_an_invalid_catalog(tmp_path, capsys):
    cat = tmp_path / "builds.json"
    broken = json.dumps({"schema": 1, "builds": [{"id": "old"}]}).encode()
    cat.write_bytes(broken)
    assert make_build.main(maker_args(tmp_path, "--scrub")) == 3
    assert "catalog" in capsys.readouterr().err
    assert cat.read_bytes() == broken
    assert not (tmp_path / "dist").exists()  # refused before packaging, so no stray zip

    cat.write_bytes(b"not json at all")
    assert make_build.main(maker_args(tmp_path, "--scrub")) == 3
    assert cat.read_bytes() == b"not json at all"


def test_maker_package_problem_is_exit_3(tmp_path, monkeypatch, capsys):
    from vagval.core import package

    def fail(*args, **kwargs):
        raise package.PackageError(["something is wrong", "and something else"])

    monkeypatch.setattr(make_build, "build_package", fail)
    assert make_build.main(maker_args(tmp_path, "--scrub")) == 3
    err = capsys.readouterr().err
    assert "something is wrong" in err and "and something else" in err
    assert not (tmp_path / "builds.json").exists()


def test_maker_prints_skipped_as_warnings_before_the_overlay(tmp_path, capsys):
    argv = maker_args(tmp_path, "--scrub")
    broken = Path(argv[argv.index("--profile") + 1]) / "addons" / "broken.addon"
    broken.mkdir()
    (broken / "notes.txt").write_bytes(b"no addon.xml here")
    assert make_build.main(argv) == 0
    out = capsys.readouterr().out
    warning = "addons/broken.addon: no readable addon.xml"
    assert warning in out
    assert out.index(warning) < out.index("Settings carried by this build:")
    (line,) = [line for line in out.splitlines() if warning in line]
    assert "warning" in line.lower()


def test_maker_overlay_heading_and_lines(tmp_path, capsys):
    assert make_build.main(maker_args(tmp_path, "--scrub")) == 0
    lines = capsys.readouterr().out.splitlines()
    start = lines.index("Settings carried by this build:")
    assert "lookandfeel.skin = skin.estuary" in lines[start + 1 :]


# -- --publish ---


class Recorder:
    def __init__(self, fail_on=None):
        self.calls = []
        self.fail_on = fail_on

    def __call__(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        if self.fail_on is not None and args[0] == self.fail_on:
            raise subprocess.CalledProcessError(1, args)
        return subprocess.CompletedProcess(args, 0)


def test_maker_publish_runs_gh_then_git_add_and_commit_and_never_push(tmp_path, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(subprocess, "run", rec)
    argv = maker_args(tmp_path, "--scrub", "--publish", "--changelog", "Fresh start")
    zip_path = str(tmp_path / "dist" / "main-2.0.0.zip")
    cat = str(tmp_path / "builds.json")
    assert make_build.main(argv) == 0
    assert [args for args, _ in rec.calls] == [
        [
            "gh", "release", "create", "build-main-2.0.0", zip_path,
            "--repo", "vagvalas/repo.vagval",
            "--title", "VagVal Main 2.0.0",
            "--notes", "Fresh start",
        ],
        ["git", "add", cat],
        ["git", "commit", "-m", "build: main 2.0.0", "--", cat],
    ]
    for _, kwargs in rec.calls:
        assert kwargs.get("check") is True
        assert not kwargs.get("shell")
    assert not any("push" in args for args, _ in rec.calls)
    assert read_catalog(cat)[0].changelog == "Fresh start"  # the catalog is written before git add runs


def test_maker_publish_default_paths_are_the_documented_ones(tmp_path, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(subprocess, "run", rec)
    home = make_profile(tmp_path / "h")
    (tmp_path / "builds").mkdir()
    (tmp_path / "builds" / "keepmap.json").write_bytes(Path(KEEPMAP_PATH).read_bytes())
    monkeypatch.chdir(tmp_path)
    argv = [
        "--profile", home, "--build", "main", "--version", "2.0.0", "--kodi", "21", "--name", "VagVal Main",
        "--scrub", "--publish",
    ]
    assert make_build.main(argv) == 0
    gh, add, commit = [args for args, _ in rec.calls]
    assert gh == [
        "gh", "release", "create", "build-main-2.0.0", "dist/main-2.0.0.zip",
        "--repo", "vagvalas/repo.vagval", "--title", "VagVal Main 2.0.0", "--notes", "",
    ]
    assert add == ["git", "add", "builds/builds.json"]
    assert commit == ["git", "commit", "-m", "build: main 2.0.0", "--", "builds/builds.json"]


def test_maker_without_publish_never_runs_a_command(tmp_path):
    # The autouse guard raises if subprocess.run is called.
    assert make_build.main(maker_args(tmp_path, "--scrub")) == 0


def test_maker_publish_not_reached_when_packaging_fails(tmp_path, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(subprocess, "run", rec)
    assert make_build.main(maker_args(tmp_path, "--publish")) == 2  # credentials, no --scrub
    assert rec.calls == []


@pytest.mark.parametrize("failing", ["gh", "git"])
def test_maker_publish_failure_is_exit_3(tmp_path, monkeypatch, capsys, failing):
    rec = Recorder(fail_on=failing)
    monkeypatch.setattr(subprocess, "run", rec)
    assert make_build.main(maker_args(tmp_path, "--scrub", "--publish")) == 3
    assert failing in capsys.readouterr().err
    assert not any(args[1:2] == ["push"] for args, _ in rec.calls)
    if failing == "gh":  # no release, so the catalog must not advertise one and git must not run
        assert [args[0] for args, _ in rec.calls] == ["gh"]
        assert not (tmp_path / "builds.json").exists()


def test_maker_publish_without_gh_installed_is_exit_3(tmp_path, monkeypatch, capsys):
    def missing(args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory: 'gh'")

    monkeypatch.setattr(subprocess, "run", missing)
    assert make_build.main(maker_args(tmp_path, "--scrub", "--publish")) == 3
    assert "gh" in capsys.readouterr().err


# ---- the build checker --------------------------------------------------------------------------------


def good_zip(tmp_path, name="good.zip", **manifest_over):
    """A build zip that passes the validator (id main, version 2.0.0, Kodi 21)."""
    return write_zip(tmp_path / name, good_build_members(**manifest_over))


def zip_with_dll(tmp_path, name="dll.zip"):
    members = good_build_members()
    members["addons/plugin.video.seren/native.dll"] = b"MZ native code"
    return write_zip(tmp_path / name, members)


def entry_dict(zip_path, **override):
    """The catalog entry (as JSON) that describes zip_path; override replaces fields."""
    entry = {
        "id": "main",
        "builder": "vagvalas",
        "name": "VagVal Main",
        "version": "2.0.0",
        "kodi": {"min": "21.0.0", "max": "21.89.99"},
        "url": "https://example.invalid/main-2.0.0.zip",
        "size": os.path.getsize(zip_path),
        "sha256": sha256_file(zip_path),
        "skin": "skin.estuary",
    }
    entry.update(override)
    return entry


def catalog_with(tmp_path, *entries, name="catalog.json"):
    """Write a catalog holding entries (dicts); returns its path."""
    path = tmp_path / name
    path.write_text(json.dumps({"schema": 1, "builds": list(entries)}), encoding="utf-8")
    return str(path)


def serve(monkeypatch, zips):
    """Replace check_build.fetch_to with a copy from a local zip (url -> path); returns the list of (url, dest)."""
    calls = []

    def fake(url, dest):
        calls.append((url, dest))
        if zips[url] is None:
            raise OSError("connection refused")
        shutil.copy(zips[url], dest)

    monkeypatch.setattr(check_build, "fetch_to", fake)
    return calls


def check_args(tmp_path, *extra, **override):
    options = {"--keepmap": KEEPMAP_PATH, "--download-dir": str(tmp_path / "dl")}
    for key, value in override.items():
        options["--" + key] = value
    argv = []
    for key, value in options.items():
        if value is not None:
            argv += [key, value]
    return argv + list(extra)


# -- a local zip, no catalog ---


def test_check_local_good_zip(tmp_path, capsys):
    assert check_build.main(["--zip", good_zip(tmp_path), "--keepmap", KEEPMAP_PATH]) == 0
    out = capsys.readouterr().out
    assert "FAIL" not in out and "OK" in out


def test_check_local_bad_zip(tmp_path, capsys):
    assert check_build.main(["--zip", zip_with_dll(tmp_path), "--keepmap", KEEPMAP_PATH]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "binary addon" in out


def test_check_local_failure_line_names_the_zip(tmp_path, capsys):
    bad = zip_with_dll(tmp_path)
    assert check_build.main(["--zip", bad, "--keepmap", KEEPMAP_PATH]) == 1
    fail_lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("FAIL")]
    assert fail_lines and all(line.startswith("FAIL %s: " % bad) for line in fail_lines)


def test_check_local_zips_are_all_checked(tmp_path, capsys):
    good = good_zip(tmp_path)
    bad = zip_with_dll(tmp_path)
    assert check_build.main(["--zip", bad, "--zip", good, "--keepmap", KEEPMAP_PATH]) == 1
    out = capsys.readouterr().out
    assert "FAIL %s: " % bad in out and "FAIL %s: " % good not in out
    assert check_build.main(["--zip", good, "--zip", good_zip(tmp_path, "again.zip"), "--keepmap", KEEPMAP_PATH]) == 0


def test_check_local_missing_or_damaged_zip(tmp_path, capsys):
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    assert check_build.main(["--zip", str(tmp_path / "nope.zip"), "--keepmap", KEEPMAP_PATH]) == 1
    assert check_build.main(["--zip", str(broken), "--keepmap", KEEPMAP_PATH]) == 1
    out = capsys.readouterr().out
    assert "nope.zip: " in out and "broken.zip: " in out and "cannot open the zip" in out


def test_check_local_zip_with_a_filled_login(tmp_path, capsys):
    members = good_build_members()
    members["userdata/addon_data/plugin.video.seren/settings.xml"] = (
        b'<settings version="2"><setting id="trakt.auth">SECRET</setting></settings>'
    )
    bad = write_zip(tmp_path / "login.zip", members)
    assert check_build.main(["--zip", bad, "--keepmap", KEEPMAP_PATH]) == 1
    assert "trakt.auth" in capsys.readouterr().out


# -- a catalog ---


def test_check_catalog_good_build(tmp_path, monkeypatch, capsys):
    zip_path = good_zip(tmp_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path))
    calls = serve(monkeypatch, {"https://example.invalid/main-2.0.0.zip": zip_path})
    assert check_build.main(["--catalog", cat] + check_args(tmp_path)) == 0
    assert "FAIL" not in capsys.readouterr().out
    (url, dest), = calls
    assert url == "https://example.invalid/main-2.0.0.zip"
    assert os.path.dirname(dest) == str(tmp_path / "dl")  # into --download-dir, which is created if need be


def test_check_catalog_checksum_mismatch(tmp_path, monkeypatch, capsys):
    zip_path = good_zip(tmp_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path, sha256="0" * 64))
    monkeypatch.setattr(check_build, "fetch_to", lambda url, dest: shutil.copy(zip_path, dest))
    assert check_build.main(["--catalog", cat, "--keepmap", KEEPMAP_PATH, "--download-dir", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "FAIL main: " in out and "sha256" in out


def test_check_catalog_size_mismatch(tmp_path, monkeypatch, capsys):
    zip_path = good_zip(tmp_path)
    size = os.path.getsize(zip_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path, size=size + 1))  # the checksum still matches
    serve(monkeypatch, {"https://example.invalid/main-2.0.0.zip": zip_path})
    assert check_build.main(["--catalog", cat] + check_args(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "FAIL main: " in out and "size" in out and "sha256" not in out


def test_check_catalog_build_that_fails_validation(tmp_path, monkeypatch, capsys):
    zip_path = zip_with_dll(tmp_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path))  # size and checksum are right; the content is not
    serve(monkeypatch, {"https://example.invalid/main-2.0.0.zip": zip_path})
    assert check_build.main(["--catalog", cat] + check_args(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "FAIL main: " in out and "binary addon" in out


def test_check_catalog_entry_must_match_the_manifest(tmp_path, monkeypatch, capsys):
    """validate_package gets the entry, so a catalog that disagrees with build.json is a failure."""
    zip_path = good_zip(tmp_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path, version="9.9.9"))
    serve(monkeypatch, {"https://example.invalid/main-2.0.0.zip": zip_path})
    assert check_build.main(["--catalog", cat] + check_args(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "FAIL main: " in out and "version" in out


def test_check_catalog_download_failure_is_reported_and_the_rest_still_checked(tmp_path, monkeypatch, capsys):
    zip_path = good_zip(tmp_path)
    broken = entry_dict(zip_path, id="gone", url="https://example.invalid/gone.zip")
    fine = entry_dict(zip_path)
    cat = catalog_with(tmp_path, broken, fine)
    calls = serve(monkeypatch, {"https://example.invalid/gone.zip": None, fine["url"]: zip_path})
    assert check_build.main(["--catalog", cat] + check_args(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "FAIL gone: " in out and "connection refused" in out
    assert "FAIL main" not in out
    assert [url for url, _ in calls] == ["https://example.invalid/gone.zip", fine["url"]]


def test_check_catalog_download_error_of_any_kind_is_a_failure_not_a_crash(tmp_path, monkeypatch, capsys):
    zip_path = good_zip(tmp_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path))

    def explode(url, dest):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(check_build, "fetch_to", explode)
    assert check_build.main(["--catalog", cat] + check_args(tmp_path)) == 1
    assert "FAIL main: " in capsys.readouterr().out


def test_check_catalog_parse_errors_fail_but_valid_entries_are_still_checked(tmp_path, monkeypatch, capsys):
    zip_path = good_zip(tmp_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path), {"id": "half"})
    calls = serve(monkeypatch, {"https://example.invalid/main-2.0.0.zip": zip_path})
    assert check_build.main(["--catalog", cat] + check_args(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "FAIL catalog: half: " in out
    assert len(calls) == 1 and "FAIL main" not in out


def test_check_catalog_duplicate_entries_fail(tmp_path, monkeypatch, capsys):
    zip_path = good_zip(tmp_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path), entry_dict(zip_path))
    serve(monkeypatch, {"https://example.invalid/main-2.0.0.zip": zip_path})
    assert check_build.main(["--catalog", cat] + check_args(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "FAIL catalog: " in out and "duplicate" in out


@pytest.mark.parametrize(
    "content",
    [b"not json", b"[]", json.dumps({"schema": 2, "builds": []}).encode(), json.dumps({"builds": []}).encode()],
)
def test_check_catalog_unusable_document_fails_without_downloading(tmp_path, capsys, content):
    cat = tmp_path / "catalog.json"
    cat.write_bytes(content)
    assert check_build.main(["--catalog", str(cat)] + check_args(tmp_path)) == 1
    assert "FAIL catalog: " in capsys.readouterr().out


def test_check_catalog_missing_file_fails(tmp_path, capsys):
    assert check_build.main(["--catalog", str(tmp_path / "nope.json")] + check_args(tmp_path)) == 1
    assert "FAIL catalog: " in capsys.readouterr().out


def test_check_catalog_and_zip_together(tmp_path, monkeypatch, capsys):
    zip_path = good_zip(tmp_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path))
    serve(monkeypatch, {"https://example.invalid/main-2.0.0.zip": zip_path})
    argv = ["--catalog", cat, "--zip", zip_with_dll(tmp_path)] + check_args(tmp_path)
    assert check_build.main(argv) == 1
    out = capsys.readouterr().out
    assert "dll.zip: " in out and "FAIL main" not in out  # the catalog build is fine, the local zip is not


def test_check_download_names_cannot_escape_the_download_dir(tmp_path, monkeypatch):
    zip_path = good_zip(tmp_path)
    nasty = entry_dict(zip_path, id="../../evil", url="https://example.invalid/evil.zip")
    cat = catalog_with(tmp_path, nasty)
    calls = serve(monkeypatch, {nasty["url"]: zip_path})
    check_build.main(["--catalog", cat] + check_args(tmp_path))
    (_, dest), = calls
    assert os.path.dirname(dest) == str(tmp_path / "dl")


def test_check_without_download_dir_uses_and_removes_a_temporary_folder(tmp_path, monkeypatch):
    zip_path = good_zip(tmp_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path))
    calls = serve(monkeypatch, {"https://example.invalid/main-2.0.0.zip": zip_path})
    assert check_build.main(["--catalog", cat, "--keepmap", KEEPMAP_PATH]) == 0
    (_, dest), = calls
    assert not os.path.exists(os.path.dirname(dest))


def test_check_unusable_download_dir_fails(tmp_path, monkeypatch, capsys):
    zip_path = good_zip(tmp_path)
    cat = catalog_with(tmp_path, entry_dict(zip_path))
    blocker = tmp_path / "file"
    blocker.write_bytes(b"x")
    serve(monkeypatch, {"https://example.invalid/main-2.0.0.zip": zip_path})
    assert check_build.main(["--catalog", cat] + check_args(tmp_path, **{"download-dir": str(blocker / "dl")})) == 1
    assert "FAIL" in capsys.readouterr().out


def test_published_catalog_is_valid():
    """The catalog in the repo parses with no errors. No emptiness check and no network: it lists real builds once published."""
    with open(os.path.join(ROOT, "builds", "builds.json"), "rb") as f:
        _entries, errors = parse_catalog(f.read())
    assert errors == []


# -- the keepmap and the command line ---


def test_check_bad_keepmap_fails(tmp_path, capsys):
    bad = tmp_path / "keepmap.json"
    bad.write_bytes(b"not json")
    assert check_build.main(["--zip", good_zip(tmp_path), "--keepmap", str(bad)]) == 1
    assert "FAIL keepmap: " in capsys.readouterr().out
    assert check_build.main(["--zip", good_zip(tmp_path), "--keepmap", str(tmp_path / "nope.json")]) == 1
    assert "FAIL keepmap: " in capsys.readouterr().out


def test_check_keepmap_defaults_to_the_repo_path(tmp_path, monkeypatch):
    (tmp_path / "builds").mkdir()
    (tmp_path / "builds" / "keepmap.json").write_bytes(Path(KEEPMAP_PATH).read_bytes())
    zip_path = good_zip(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert check_build.main(["--zip", zip_path]) == 0


def test_check_needs_something_to_check(capsys):
    assert check_build.main(["--keepmap", KEEPMAP_PATH]) == 1
    assert "--catalog" in capsys.readouterr().err


def test_check_usage_errors_are_exit_1(capsys):
    assert check_build.main(["--nonsense"]) == 1
    assert capsys.readouterr().err


def test_check_output_is_one_line_per_problem_whatever_the_catalog_says(tmp_path, capsys):
    """A catalog can hold any text; a line break in it must not let it start a line of its own in the CI log."""
    cat = catalog_with(tmp_path, {"id": "bad\n::error::boom\r::warning::hi"})
    assert check_build.main(["--catalog", cat] + check_args(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "::error::boom" in out  # still shown, but in the middle of a line
    assert not any(line.startswith("::") for line in out.splitlines())
    assert [line for line in out.splitlines() if "::error::boom" in line][0].startswith("FAIL catalog: ")


# -- the real download ---


class FakeResponse:
    def __init__(self, data, fail_after=None):
        self._stream = io.BytesIO(data)
        self._fail_after = fail_after

    def read(self, amt=-1):
        if self._fail_after is not None and self._stream.tell() >= self._fail_after:
            raise OSError("connection reset")
        return self._stream.read(amt)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_urlopen(monkeypatch, response):
    seen = {}

    def urlopen(request, *args, **kwargs):
        seen["request"] = request
        seen["args"] = args
        seen["kwargs"] = kwargs
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return seen


def test_fetch_to_writes_the_body_with_verified_tls_and_the_wizard_user_agent(tmp_path, monkeypatch):
    seen = fake_urlopen(monkeypatch, FakeResponse(b"zip body" * 100000))
    dest = str(tmp_path / "out.zip")
    real_fetch_to("https://example.invalid/a.zip", dest)
    assert Path(dest).read_bytes() == b"zip body" * 100000
    assert seen["request"].full_url == "https://example.invalid/a.zip"
    assert dict(seen["request"].header_items())["User-agent"] == "VAGVAL-Wizard/2.0.0"
    context = seen["kwargs"]["context"]
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
    assert seen["kwargs"]["timeout"] > 0
    assert os.listdir(str(tmp_path)) == ["out.zip"]  # no .part left behind


@pytest.mark.parametrize(
    "url", ["http://example.invalid/a.zip", "file:///etc/passwd", "ftp://example.invalid/a.zip", "a.zip", ""]
)
def test_fetch_to_refuses_anything_but_https(tmp_path, url):
    # The autouse guard makes urlopen raise AssertionError, so a call that got past the check would fail differently.
    with pytest.raises(ValueError):
        real_fetch_to(url, str(tmp_path / "out.zip"))
    assert os.listdir(str(tmp_path)) == []


def test_fetch_to_http_error_leaves_nothing_behind(tmp_path, monkeypatch):
    fake_urlopen(monkeypatch, urllib.error.HTTPError("https://example.invalid/a.zip", 404, "Not Found", {}, None))
    with pytest.raises(urllib.error.HTTPError):
        real_fetch_to("https://example.invalid/a.zip", str(tmp_path / "out.zip"))
    assert os.listdir(str(tmp_path)) == []


def test_fetch_to_interrupted_download_leaves_no_file(tmp_path, monkeypatch):
    dest = tmp_path / "out.zip"
    dest.write_bytes(b"an older download")
    fake_urlopen(monkeypatch, FakeResponse(b"x" * 100, fail_after=10))
    with pytest.raises(OSError):
        real_fetch_to("https://example.invalid/a.zip", str(dest))
    assert dest.read_bytes() == b"an older download" and os.listdir(str(tmp_path)) == ["out.zip"]
