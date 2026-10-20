"""Tests for the owner's command-line tools in tools/. Each tool is loaded from its file, so no tools/ on sys.path."""

import hashlib
import importlib.util
import json
import os
import subprocess
import zipfile
from pathlib import Path

import pytest
from helpers import make_profile

from vagval.core.catalog import parse_catalog
from vagval.core.manifest import load_manifest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
KEEPMAP_PATH = os.path.join(ROOT, "builds", "keepmap.json")


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(TOOLS, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_build = load_tool("make_build")


@pytest.fixture(autouse=True)
def no_real_subprocess(monkeypatch):
    """No test may run gh or git for real: a test that wants subprocess.run replaces this guard."""

    def refuse(*args, **kwargs):
        raise AssertionError("subprocess.run called unexpectedly: %r" % (args,))

    monkeypatch.setattr(subprocess, "run", refuse)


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

