import hashlib
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

import hub_fakes  # noqa: F401  (sets up sys.path)
from hub_fakes import KODI_UA, REPO, FakeNet, addon_xml, index_xml, make_zip

import make_hub
from hublib.config import hub_dirs, load_config
from hublib.feeds import parse_index
from hublib.index import InvalidIndex, md5_hex, render_index, validate_index, write_index
from make_hub import (UpdateReport, commit_message, main, own_ids, released_dirs,
                      render_summary, run_update)

HUB = "https://vagval.com/repo.vagval/hub/"
OFFICIAL = {"omega": "https://mirrors.example/omega/addons.xml.gz",
            "piers": "https://mirrors.example/piers/addons.xml.gz"}
TIERS = {"omega": ("20.90.0", "21.89.99"), "piers": ("21.90.0", None)}

UMB = "plugin.video.umbrella"
UMB_INFO = "https://umb.example/omega/zips/addons.xml"
UMB_DATA = "https://umb.example/omega/zips/"
UMB_DIR = "umbrella-omega-omega"
UMBRELLA = {"name": "umbrella", "kind": "feed", "pick": [UMB],
            "exclude": ["plugin.video.youtube"],
            "dirs": [{"name": "omega", "info": UMB_INFO, "datadir": UMB_DATA,
                      "minversion": "20.90.0"}]}

FEN = "plugin.video.fen"
FEN_REPO = ("Tikipeter/Tikipeter.github.io", "packages")
FEN_DATA = "https://tikipeter.github.io/packages/"
FEN_DIR = "tikipeter-main-omega"
TIKIPETER = {"name": "tikipeter", "kind": "folder", "pick": [FEN],
             "github": FEN_REPO[0], "folder": FEN_REPO[1],
             "dirs": [{"name": "main", "datadir": FEN_DATA}]}


# ---------------------------------------------------------------- helpers

LIB = "script.module.libz"
LIBS_INFO = "https://libs.example/addons.xml"
LIBS_DATA = "https://libs.example/zips/"
LIBS_DIR = "libs-main-omega"
LIBS = {"name": "libs", "kind": "feed", "pick": [LIB],
        "dirs": [{"name": "main", "info": LIBS_INFO, "datadir": LIBS_DATA}]}


def write_config(tmp_path, sources, tiers, never=None):
    raw = {"schema": 1, "base_url": HUB,
           "tiers": [{"name": t, "minversion": TIERS[t][0], "maxversion": TIERS[t][1],
                      "official": OFFICIAL[t]} for t in tiers],
           "owners": {}, "overrides": [], "sources": list(sources)}
    if never is not None:
        raw["never"] = list(never)
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    return str(path)


def setup_root(tmp_path, own=(), released=(), repository_addon=True):
    root = tmp_path / "root"
    (root / "repo" / "zips").mkdir(parents=True)
    (root / "matrix" / "zips").mkdir(parents=True)
    (root / "leia" / "zips").mkdir(parents=True)
    (root / "repo" / "zips" / "addons.xml").write_bytes(index_xml(
        addon_xml("plugin.program.vagval", "1.0"), *[addon_xml(i, "1.0") for i in own]))
    (root / "matrix" / "zips" / "addons.xml").write_bytes(
        index_xml(addon_xml("plugin.video.seren", "3.0")))
    (root / "leia" / "zips" / "addons.xml").write_bytes(
        index_xml(addon_xml("plugin.video.leiaonly", "1.0")))
    if repository_addon:
        (root / "repo" / "repository.vagval").mkdir(parents=True)
        hub_xml = "".join("<dir><info>%s%s/addons.xml</info></dir>" % (HUB, n)
                          for n in released)
        (root / "repo" / "repository.vagval" / "addon.xml").write_bytes((
            '<addon id="repository.vagval" version="1.5">'
            '<extension point="xbmc.addon.repository">'
            "<dir><info>https://vagval.com/repo.vagval/repo/zips/addons.xml</info></dir>"
            "%s</extension></addon>" % hub_xml).encode("utf-8"))
    return str(root)


def env(tmp_path, sources=(UMBRELLA,), tiers=("omega",), never=None, **root_kw):
    """(config, config path, repo root, hub root)."""
    path = write_config(tmp_path, sources, tiers, never)
    root = setup_root(tmp_path, **root_kw)
    return load_config(path), path, root, os.path.join(root, "hub")


def umb_zip(addon_id, version):
    return "%s%s/%s-%s.zip" % (UMB_DATA, addon_id, addon_id, version)


def fen_zip(version):
    return "%s%s-%s.zip" % (FEN_DATA, FEN, version)


def make_net(feed=((UMB, "6.8.04"),), missing=(), fen=None, unknown=()):
    """Official indexes + the Umbrella feed (+ Tikipeter's folder when fen is a version).

    feed: addon_xml() argument tuples. Every feed zip answers except (id, version) in
    missing (404) or unknown (an inconclusive check, e.g. a timeout or a 503).
    """
    pages = {url: index_xml(addon_xml("script.module.requests", "2.31.0"))
             for url in OFFICIAL.values()}
    pages[UMB_INFO] = index_xml(*(addon_xml(*a) for a in feed))
    ok = set(umb_zip(a[0], a[1]) for a in feed
             if (a[0], a[1]) not in missing and (a[0], a[1]) not in unknown)
    folders = {}
    if fen is not None:
        folders[FEN_REPO] = ["README.md", "%s-4.0.1.zip" % FEN, "%s-%s.zip" % (FEN, fen)]
        pages[fen_zip(fen)] = make_zip({"%s/addon.xml" % FEN: addon_xml(FEN, fen)})
        ok.add(fen_zip(fen))
    return FakeNet(pages, ok, folders, set(umb_zip(i, v) for i, v in unknown))


def index_path(hub, name):
    return os.path.join(hub, name, "addons.xml")


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def versions(hub, name):
    return {i: e.version for i, e in parse_index(read_bytes(index_path(hub, name))).items()}


def snapshot(top, skip):
    out = {}
    for dirpath, dirnames, filenames in os.walk(top):
        dirnames[:] = [d for d in dirnames
                       if os.path.abspath(os.path.join(dirpath, d)) != os.path.abspath(skip)]
        rel = os.path.relpath(dirpath, top)
        out[rel + "/"] = None
        for name in filenames:
            path = os.path.join(dirpath, name)
            out[os.path.join(rel, name)] = (read_bytes(path), os.stat(path).st_mtime_ns)
    return out


class CountingNet(FakeNet):
    def __init__(self, *args, **kwargs):
        FakeNet.__init__(self, *args, **kwargs)
        self.checked = []

    def url_status(self, url, user_agent=None):
        self.checked.append(url)
        return FakeNet.url_status(self, url, user_agent)


def counting(net):
    return CountingNet(net.pages, net.ok_urls, net.folders, net.unknown_urls)


# ---------------------------------------------------------------- brief tests

def test_update_writes_indexes_and_reports_change(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    report = run_update(cfg, hub, root, make_net())
    data = read_bytes(index_path(hub, UMB_DIR))
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04"}
    assert read_bytes(index_path(hub, UMB_DIR) + ".md5") == \
        hashlib.md5(data).hexdigest().encode("ascii")
    assert report.changes == ["plugin.video.umbrella new"]
    assert report.changed_dirs == [UMB_DIR]
    assert report.problems == []
    assert report.failed_sources == []


def test_update_second_run_no_change(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    net = make_net()
    run_update(cfg, hub, root, net)
    paths = [index_path(hub, UMB_DIR), index_path(hub, UMB_DIR) + ".md5"]
    for p in paths:
        os.utime(p, ns=(1000000000, 1000000000))
    before = [(read_bytes(p), os.stat(p).st_mtime_ns) for p in paths]
    report = run_update(cfg, hub, root, net)
    assert report.changed_dirs == []
    assert report.changes == []
    assert [(read_bytes(p), os.stat(p).st_mtime_ns) for p in paths] == before


def test_failed_source_keeps_last_good(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net())
    paths = [index_path(hub, UMB_DIR), index_path(hub, UMB_DIR) + ".md5"]
    before = [read_bytes(p) for p in paths]
    net = make_net(feed=((UMB, "6.8.05"),))
    net.pages[UMB_INFO] = b"<html>404</html>"
    report = run_update(cfg, hub, root, net)
    assert [read_bytes(p) for p in paths] == before
    assert "umbrella" in report.failed_sources
    assert report.changed_dirs == []
    assert report.changes == []
    assert any(p.startswith("umbrella: source failed") for p in report.problems)


def test_official_index_failure_writes_nothing(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    net = make_net()
    del net.pages[OFFICIAL["omega"]]
    with pytest.raises(SystemExit) as exc:
        run_update(cfg, hub, root, net)
    assert exc.value.code == 2
    assert not os.path.exists(hub)


def test_missing_zip_keeps_previous_version(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03"),)))
    net = make_net(feed=((UMB, "6.8.04"),), missing={(UMB, "6.8.04")})
    net.ok_urls.add(umb_zip(UMB, "6.8.03"))
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {UMB: "6.8.03"}
    assert "plugin.video.umbrella 6.8.04: zip missing, kept 6.8.03" in report.problems
    assert report.changes == []
    assert report.failed_sources == []


def test_folder_source_reuses_entry_when_unchanged(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(TIKIPETER,))
    first = make_net(fen="4.0.50")
    run_update(cfg, hub, root, first)
    assert fen_zip("4.0.50") in first.fetched
    net = make_net(fen="4.0.50")
    report = run_update(cfg, hub, root, net)
    assert fen_zip("4.0.50") not in net.fetched
    assert report.changed_dirs == []
    assert report.failed_sources == []


def test_folder_source_writes_path(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(TIKIPETER,))
    report = run_update(cfg, hub, root, make_net(fen="4.0.50"))
    data = read_bytes(index_path(hub, FEN_DIR))
    assert b"<path>plugin.video.fen-4.0.50.zip</path>" in data
    entry = parse_index(data)[FEN]
    assert (entry.version, entry.path) == ("4.0.50", "plugin.video.fen-4.0.50.zip")
    assert report.changes == ["plugin.video.fen new"]


def test_unreleased_dirs_reported(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(UMBRELLA, TIKIPETER), tiers=("omega", "piers"))
    report = run_update(cfg, hub, root, make_net(fen="4.0.50"))
    assert report.unreleased == ["umbrella-omega-omega", "umbrella-omega-piers",
                                 "tikipeter-main-omega", "tikipeter-main-piers"]


def test_commit_message_single_and_many():
    one = UpdateReport(["plugin.video.prism 5.0.76 → 5.0.77"], [], [], [], ["prism-main-omega"])
    assert commit_message(one).splitlines() == ["hub: plugin.video.prism 5.0.76 → 5.0.77"]
    many = UpdateReport(["a 1 → 2", "b new", "c removed"], ["p"], [], [], ["x"])
    assert commit_message(many).splitlines() == [
        "hub: 3 changes", "", "a 1 → 2", "b new", "c removed"]
    none = UpdateReport([], [], [], [], [])
    assert commit_message(none).splitlines() == ["hub: no changes"]
    refresh = UpdateReport([], ["p"], [], [], ["prism-main-omega"])
    assert commit_message(refresh).splitlines() == ["hub: metadata refresh"]


def test_update_never_writes_outside_hub(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(UMBRELLA, TIKIPETER), tiers=("omega", "piers"))
    before = snapshot(str(tmp_path), hub)
    run_update(cfg, hub, root, make_net(fen="4.0.50"))
    broken = make_net(feed=((UMB, "6.8.05"),), fen="4.0.51")
    broken.pages[UMB_INFO] = b"<html>404</html>"
    run_update(cfg, hub, root, broken)
    assert snapshot(str(tmp_path), hub) == before
    assert sorted(os.listdir(hub)) == ["tikipeter-main-omega", "tikipeter-main-piers",
                                       "umbrella-omega-omega", "umbrella-omega-piers"]


# ---------------------------------------------------------------- rulings

def test_feed_fetched_once_and_zip_checked_once_across_tiers(tmp_path):
    cfg, _, root, hub = env(tmp_path, tiers=("omega", "piers"))
    net = counting(make_net())
    report = run_update(cfg, hub, root, net)
    assert net.fetched.count(UMB_INFO) == 1
    assert net.checked == [umb_zip(UMB, "6.8.04")]
    assert versions(hub, "umbrella-omega-omega") == {UMB: "6.8.04"}
    assert versions(hub, "umbrella-omega-piers") == {UMB: "6.8.04"}
    assert report.changes == ["plugin.video.umbrella new"]


def test_missing_zip_without_previous_is_dropped(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    report = run_update(cfg, hub, root, make_net(missing={(UMB, "6.8.04")}))
    assert versions(hub, UMB_DIR) == {}
    assert "plugin.video.umbrella: zip missing, dropped" in report.problems
    assert report.changes == []


def test_dropped_dependency_drops_dependents(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    net = make_net(feed=((UMB, "6.8.04", [("lib.x", "1.0", False)]), ("lib.x", "1.0")),
                   missing={("lib.x", "1.0")})
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {}
    assert "lib.x: zip missing, dropped" in report.problems
    assert "plugin.video.umbrella: dropped (needs lib.x >= 1.0, not available)" \
        in report.problems
    assert report.changes == []


def test_cascade_repeats_and_ignores_optional_requirements(tmp_path):
    q, mid, lib = "plugin.video.q", "script.module.mid", "script.module.libx"
    cfg, _, root, hub = env(tmp_path, sources=(dict(UMBRELLA, pick=[UMB, q]),))
    net = make_net(feed=((UMB, "6.8.04", [(lib, "1.0", True)]),
                         (q, "1.0", [(mid, "1.0", False)]),
                         (mid, "1.0", [(lib, "1.0", False)]),
                         (lib, "1.0")),
                   missing={(lib, "1.0")})
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04"}
    assert "script.module.mid: dropped (needs script.module.libx >= 1.0, not available)" \
        in report.problems
    assert "plugin.video.q: dropped (needs script.module.mid >= 1.0, not available)" \
        in report.problems


def test_dependency_kept_at_older_version_does_not_cascade(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03", [("lib.x", "1.0", False)]),
                                              ("lib.x", "1.0"))))
    net = make_net(feed=((UMB, "6.8.04", [("lib.x", "1.0", False)]), ("lib.x", "1.1")),
                   missing={("lib.x", "1.1")})
    net.ok_urls.add(umb_zip("lib.x", "1.0"))
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04", "lib.x": "1.0"}
    assert "lib.x 1.1: zip missing, kept 1.0" in report.problems
    assert not any("dropped" in p for p in report.problems)


def test_metadata_only_change_commits_as_metadata_refresh(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.04", (), None, "old"),)))
    report = run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.04", (), None, "new"),)))
    assert report.changes == []
    assert report.changed_dirs == [UMB_DIR]
    assert commit_message(report).splitlines() == ["hub: metadata refresh"]


def test_changes_report_versions_and_removals_sorted(tmp_path):
    cfg, _, root, hub = env(tmp_path, tiers=("omega", "piers"))
    dep = ("script.module.u", "1.0", False)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03", [dep]),
                                              ("script.module.u", "1.0"))))
    report = run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.04"),)))
    assert report.changes == ["plugin.video.umbrella 6.8.03 → 6.8.04",
                              "script.module.u removed"]
    assert report.changed_dirs == ["umbrella-omega-omega", "umbrella-omega-piers"]


def test_unparsable_last_good_of_failed_source_is_replaced_with_empty_index(tmp_path):
    # Final review I4 (inverted): a broken file would fail Kodi's whole-repository refresh.
    cfg, _, root, hub = env(tmp_path)
    os.makedirs(os.path.join(hub, UMB_DIR))
    with open(index_path(hub, UMB_DIR), "wb") as f:
        f.write(b"<addons><addon")
    net = make_net()
    del net.pages[UMB_INFO]
    report = run_update(cfg, hub, root, net)
    data = read_bytes(index_path(hub, UMB_DIR))
    assert data == render_index([])
    assert read_bytes(index_path(hub, UMB_DIR) + ".md5") == \
        hashlib.md5(data).hexdigest().encode("ascii")
    assert report.failed_sources == ["umbrella"]
    assert any(p.startswith(UMB_DIR + ": last index unreadable") for p in report.problems)
    assert UMB_DIR + ": unreadable index replaced with an empty one" in report.problems
    assert report.changed_dirs == [UMB_DIR]
    assert report.changes == []


def test_unparsable_last_good_of_healthy_source_is_replaced(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    os.makedirs(os.path.join(hub, UMB_DIR))
    with open(index_path(hub, UMB_DIR), "wb") as f:
        f.write(b"<addons><addon")
    report = run_update(cfg, hub, root, make_net())
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04"}
    assert any(p.startswith(UMB_DIR + ": last index unreadable") for p in report.problems)
    assert report.changes == ["plugin.video.umbrella new"]
    assert report.changed_dirs == [UMB_DIR]


def test_empty_index_written_when_nothing_placed(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    report = run_update(cfg, hub, root, make_net(feed=(("script.module.other", "1.0"),)))
    data = read_bytes(index_path(hub, UMB_DIR))
    assert data == render_index([])
    assert read_bytes(index_path(hub, UMB_DIR) + ".md5") == \
        hashlib.md5(data).hexdigest().encode("ascii")
    assert "omega: plugin.video.umbrella not found in umbrella" in report.problems
    assert report.changed_dirs == [UMB_DIR]
    assert report.failed_sources == []


def test_failed_source_on_first_run_gets_empty_index(tmp_path):
    cfg, _, root, hub = env(tmp_path, tiers=("omega", "piers"))
    net = make_net()
    del net.pages[UMB_INFO]
    report = run_update(cfg, hub, root, net)
    for name in ("umbrella-omega-omega", "umbrella-omega-piers"):
        assert read_bytes(index_path(hub, name)) == render_index([])
        assert os.path.exists(index_path(hub, name) + ".md5")
    assert report.failed_sources == ["umbrella"]
    assert report.changed_dirs == ["umbrella-omega-omega", "umbrella-omega-piers"]
    assert report.changes == []


def test_invalid_rendered_index_keeps_old_file(tmp_path, monkeypatch):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03"),)))
    before = read_bytes(index_path(hub, UMB_DIR))
    real = make_hub.validate_index

    def picky(data):
        if b"6.8.04" in data:
            raise InvalidIndex("addon without id/version")
        real(data)

    monkeypatch.setattr(make_hub, "validate_index", picky)
    report = run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.04"),)))
    assert read_bytes(index_path(hub, UMB_DIR)) == before
    assert report.failed_sources == ["umbrella"]
    assert any("invalid index" in p for p in report.problems)
    assert report.changes == []
    assert report.changed_dirs == []


def test_folder_source_downloads_new_zip(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(TIKIPETER,))
    run_update(cfg, hub, root, make_net(fen="4.0.50"))
    net = make_net(fen="4.0.51")
    report = run_update(cfg, hub, root, net)
    assert fen_zip("4.0.51") in net.fetched
    assert parse_index(read_bytes(index_path(hub, FEN_DIR)))[FEN].path == \
        "plugin.video.fen-4.0.51.zip"
    assert report.changes == ["plugin.video.fen 4.0.50 → 4.0.51"]


def test_folder_source_without_matching_zip_fails(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(TIKIPETER,))
    net = make_net(fen="4.0.50")
    net.folders[FEN_REPO] = ["README.md", "plugin.video.other-1.0.zip"]
    report = run_update(cfg, hub, root, net)
    assert report.failed_sources == ["tikipeter"]
    assert read_bytes(index_path(hub, FEN_DIR)) == render_index([])


def test_folder_zip_with_other_id_fails(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(TIKIPETER,))
    run_update(cfg, hub, root, make_net(fen="4.0.50"))
    before = read_bytes(index_path(hub, FEN_DIR))
    net = make_net(fen="4.0.51")
    net.pages[fen_zip("4.0.51")] = make_zip(
        {"%s/addon.xml" % FEN: addon_xml("plugin.video.other", "4.0.51")})
    report = run_update(cfg, hub, root, net)
    assert report.failed_sources == ["tikipeter"]
    assert read_bytes(index_path(hub, FEN_DIR)) == before


def test_one_failed_source_does_not_stop_the_others(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(UMBRELLA, TIKIPETER))
    net = make_net(fen="4.0.50")
    del net.pages[UMB_INFO]
    report = run_update(cfg, hub, root, net)
    assert report.failed_sources == ["umbrella"]
    assert versions(hub, FEN_DIR) == {FEN: "4.0.50"}
    assert report.changes == ["plugin.video.fen new"]


def test_own_ids_guard_is_applied(tmp_path):
    cfg, _, root, hub = env(tmp_path, own=(UMB,))
    report = run_update(cfg, hub, root, make_net())
    assert versions(hub, UMB_DIR) == {}
    assert any("refused" in p for p in report.problems)


def test_released_dirs_are_not_unreleased(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(UMBRELLA, TIKIPETER),
                            released=("umbrella-omega-omega",))
    report = run_update(cfg, hub, root, make_net(fen="4.0.50"))
    assert report.unreleased == ["tikipeter-main-omega"]


def test_missing_repository_addon_means_all_unreleased(tmp_path):
    cfg, _, root, hub = env(tmp_path, repository_addon=False)
    report = run_update(cfg, hub, root, make_net())
    assert report.unreleased == [UMB_DIR]


# ---------------------------------------------------------------- helpers of make_hub

def test_own_ids_reads_repo_and_matrix(tmp_path):
    root = setup_root(tmp_path, own=("plugin.video.mine",))
    assert own_ids(root) == {"plugin.program.vagval", "plugin.video.mine", "plugin.video.seren"}
    os.remove(os.path.join(root, "matrix", "zips", "addons.xml"))
    assert own_ids(root) == {"plugin.program.vagval", "plugin.video.mine"}


def test_released_dirs_reads_hub_dirs_only():
    xml = ('<addon id="repository.vagval" version="1.5">'
           '<extension point="xbmc.addon.repository">'
           "<dir><info>https://vagval.com/repo.vagval/repo/zips/addons.xml</info></dir>"
           "<dir><info>%sumbrella-omega-omega/addons.xml</info></dir>"
           "<dir><info>%sprism-main-piers/addons.xml</info></dir>"
           "</extension></addon>" % (HUB, HUB)).encode("utf-8")
    assert released_dirs(xml, HUB) == {"umbrella-omega-omega", "prism-main-piers"}


def test_render_summary_sections():
    report = UpdateReport(["plugin.video.umbrella new"],
                          ["umbrella: source failed: expected <addons> root, got <html>"],
                          ["umbrella"], [], [UMB_DIR])
    text = render_summary(report)
    for title in ("Updated", "Problems", "Failing sources", "Not released yet"):
        assert "### " + title in text
    assert "- plugin.video.umbrella new" in text
    assert "- umbrella\n" in text
    assert "got \\<html>" in text
    unreleased = text.split("### Not released yet", 1)[1]
    assert "None." in unreleased


# ---------------------------------------------------------------- CLI

def test_main_update_writes_summary_and_message(tmp_path, monkeypatch, capsys):
    _, path, root, hub = env(tmp_path)
    monkeypatch.setattr(make_hub, "Net", lambda: make_net())
    summary = tmp_path / "summary.md"
    message = tmp_path / "msg.txt"
    rc = main(["update", "--sources", path, "--hub", hub, "--repo-root", root,
               "--summary", str(summary), "--message", str(message)])
    assert rc == 0
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04"}
    text = summary.read_text(encoding="utf-8")
    assert "### Updated" in text and "- plugin.video.umbrella new" in text
    assert message.read_text(encoding="utf-8").splitlines()[0] == \
        "hub: plugin.video.umbrella new"
    assert "### Updated" in capsys.readouterr().out


def test_main_failing_source_still_exits_0(tmp_path, monkeypatch):
    _, path, root, hub = env(tmp_path)
    net = make_net()
    del net.pages[UMB_INFO]
    monkeypatch.setattr(make_hub, "Net", lambda: net)
    summary = tmp_path / "summary.md"
    rc = main(["update", "--sources", path, "--hub", hub, "--repo-root", root,
               "--summary", str(summary)])
    assert rc == 0
    failing = summary.read_text(encoding="utf-8").split("### Failing sources", 1)[1]
    assert failing.split("###", 1)[0].strip() == "- umbrella"


def test_main_config_error_returns_2(tmp_path, capsys):
    root = setup_root(tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema": 2}), encoding="utf-8")
    rc = main(["update", "--sources", str(bad), "--hub", os.path.join(root, "hub"),
               "--repo-root", root])
    assert rc == 2
    assert "schema" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(root, "hub"))


def test_script_runs_from_any_directory(tmp_path):
    proc = subprocess.run([sys.executable, os.path.join(REPO, "tools", "make_hub.py"),
                           "update", "--help"],
                          cwd=str(tmp_path), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.returncode == 0, proc.stderr
    assert b"--repo-root" in proc.stdout


# ---------------------------------------------------------------- release

FIXTURES = os.path.join(REPO, "tests", "fixtures", "hub")
SMALL_SOURCES = os.path.join(FIXTURES, "sources_small.json")
LOCAL = "http://10.0.0.2:8000/"


def release_addon(tmp_path):
    """The 1.5 fixture rolled back to 1.4, written to tmp_path/addon.xml."""
    data = read_bytes(os.path.join(FIXTURES, "repository_addon_1.5.xml"))
    old = b'name="VagVal\'s repo" version="1.5"'
    assert old in data
    path = tmp_path / "addon.xml"
    path.write_bytes(data.replace(old, b'name="VagVal\'s repo" version="1.4"'))
    return path


def repo_dirs(data):
    root = ET.fromstring(data)
    return root, root.find("extension[@point='xbmc.addon.repository']").findall("dir")


def ready_hub(tmp_path):
    """tmp_path/hub with a valid index and md5 for every hub dir of SMALL_SOURCES."""
    hub = str(tmp_path / "hub")
    for d in hub_dirs(load_config(SMALL_SOURCES)):
        write_index(hub, d.name, render_index([]))
    return hub


def test_release_rewrites_addon_in_place(tmp_path, capsys):
    addon = release_addon(tmp_path)
    rc = main(["release", "--sources", SMALL_SOURCES, "--addon", str(addon),
               "--version", "1.5", "--hub", ready_hub(tmp_path)])
    assert rc == 0
    root, dirs = repo_dirs(addon.read_bytes())
    assert root.get("version") == "1.5"
    assert root.get("name") == "VagVal Hub"
    expected = hub_dirs(load_config(SMALL_SOURCES))
    assert len(expected) == 6
    hub = [d for d in dirs if d.findtext("info").startswith(HUB)]
    assert [d.findtext("info") for d in hub] == \
        [HUB + d.name + "/addons.xml" for d in expected]
    assert [d.findtext("datadir") for d in hub] == [d.datadir for d in expected]
    assert [d.findtext("info") for d in dirs[:3]] == [
        "https://vagval.com/repo.vagval/%s/zips/addons.xml" % t
        for t in ("repo", "leia", "matrix")]
    assert len(dirs) == 3 + len(expected)
    assert str(addon) in capsys.readouterr().out


def test_release_output_and_base_url(tmp_path):
    addon = release_addon(tmp_path)
    before = addon.read_bytes()
    out = tmp_path / "other.xml"
    rc = main(["release", "--sources", SMALL_SOURCES, "--addon", str(addon),
               "--version", "1.5", "--output", str(out), "--base-url", LOCAL,
               "--hub", ready_hub(tmp_path)])
    assert rc == 0
    assert addon.read_bytes() == before
    root, dirs = repo_dirs(out.read_bytes())
    assert root.get("version") == "1.5"
    infos = [d.findtext("info") for d in dirs]
    hub = [i for i in infos if i.startswith(LOCAL + "hub/")]
    assert len(hub) == 6
    assert all(d.findtext("checksum").startswith(LOCAL + "hub/") for d in dirs[3:])
    assert infos[0] == LOCAL + "repo/zips/addons.xml"
    assert not any(i.startswith(HUB) for i in infos)


def test_release_config_error_returns_2_and_leaves_addon(tmp_path, capsys):
    addon = release_addon(tmp_path)
    before = addon.read_bytes()
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema": 2}), encoding="utf-8")
    rc = main(["release", "--sources", str(bad), "--addon", str(addon), "--version", "1.5"])
    assert rc == 2
    assert "schema" in capsys.readouterr().err
    assert addon.read_bytes() == before


# I5: release refuses unless every hub dir has a valid index with a matching md5

@pytest.mark.parametrize("damage, reason", [
    ("missing index", "tikipeter-main-omega: no addons.xml"),
    ("md5 mismatch", "tikipeter-main-omega: addons.xml.md5 does not match"),
    ("missing md5", "tikipeter-main-omega: no addons.xml.md5"),
    ("invalid index", "tikipeter-main-omega: index does not parse"),
])
@pytest.mark.parametrize("output", [False, True])
def test_release_refuses_without_valid_hub_indexes(tmp_path, capsys, damage, reason, output):
    addon = release_addon(tmp_path)
    before = addon.read_bytes()
    hub = ready_hub(tmp_path)
    path = os.path.join(hub, "tikipeter-main-omega", "addons.xml")
    if damage == "missing index":
        os.remove(path)
    elif damage == "md5 mismatch":
        with open(path + ".md5", "w") as f:
            f.write("0" * 32)
    elif damage == "missing md5":
        os.remove(path + ".md5")
    else:
        with open(path, "wb") as f:
            f.write(b"<addons><addon")
    out = tmp_path / "other.xml"
    args = ["release", "--sources", SMALL_SOURCES, "--addon", str(addon),
            "--version", "1.5", "--hub", hub]
    if output:
        args += ["--output", str(out), "--base-url", LOCAL]
    rc = main(args)
    assert rc == 2
    err = capsys.readouterr().err
    assert "refused" in err and "update" in err and reason in err
    assert addon.read_bytes() == before
    assert not out.exists()


def test_release_hub_defaults_to_hub_in_the_current_directory(tmp_path, monkeypatch):
    addon = release_addon(tmp_path)
    before = addon.read_bytes()
    monkeypatch.chdir(tmp_path)
    assert main(["release", "--sources", SMALL_SOURCES, "--addon", str(addon),
                 "--version", "1.5"]) == 2
    assert addon.read_bytes() == before
    ready_hub(tmp_path)
    assert main(["release", "--sources", SMALL_SOURCES, "--addon", str(addon),
                 "--version", "1.5"]) == 0
    assert repo_dirs(addon.read_bytes())[0].get("version") == "1.5"


def test_release_base_url_gets_trailing_slash(tmp_path):
    addon = release_addon(tmp_path)
    out = tmp_path / "other.xml"
    rc = main(["release", "--sources", SMALL_SOURCES, "--addon", str(addon),
               "--version", "1.5", "--output", str(out), "--base-url", LOCAL.rstrip("/"),
               "--hub", ready_hub(tmp_path)])
    assert rc == 0
    _, dirs = repo_dirs(out.read_bytes())
    assert dirs[0].findtext("info") == LOCAL + "repo/zips/addons.xml"
    assert dirs[3].findtext("info").startswith(LOCAL + "hub/")


# ---------------------------------------------------------------- final review fix wave

def test_unexpected_exception_in_one_source_fails_only_that_source(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(UMBRELLA, TIKIPETER))

    class Odd(FakeNet):
        def fetch(self, url, user_agent=None):
            if url == UMB_INFO:
                raise RuntimeError("odd feed")
            return FakeNet.fetch(self, url, user_agent)

    base = make_net(fen="4.0.50")
    report = run_update(cfg, hub, root, Odd(base.pages, base.ok_urls, base.folders))
    assert report.failed_sources == ["umbrella"]
    assert "umbrella: source failed: unexpected RuntimeError: odd feed" in report.problems
    assert versions(hub, FEN_DIR) == {FEN: "4.0.50"}
    assert read_bytes(index_path(hub, UMB_DIR)) == render_index([])


def test_inconclusive_zip_check_of_new_version_keeps_new_version(tmp_path):
    # Coordinator ruling (fix wave, concern 1): "unknown" counts as ok for placement.
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03"),)))
    report = run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.04"),),
                                                 unknown={(UMB, "6.8.04")}))
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04"}
    assert "plugin.video.umbrella 6.8.04: zip check inconclusive, kept 6.8.04" \
        in report.problems
    assert report.changes == ["plugin.video.umbrella 6.8.03 → 6.8.04"]
    assert report.failed_sources == []


def test_inconclusive_zip_check_of_unchanged_entry_changes_nothing(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net())
    before = read_bytes(index_path(hub, UMB_DIR))
    report = run_update(cfg, hub, root, make_net(unknown={(UMB, "6.8.04")}))
    assert read_bytes(index_path(hub, UMB_DIR)) == before
    assert "plugin.video.umbrella 6.8.04: zip check inconclusive, kept 6.8.04" \
        in report.problems
    assert report.changed_dirs == []


def test_inconclusive_zip_check_without_last_good_keeps_new_entry(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    report = run_update(cfg, hub, root, make_net(unknown={(UMB, "6.8.04")}))
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04"}
    assert "plugin.video.umbrella 6.8.04: zip check inconclusive, kept 6.8.04" \
        in report.problems
    assert report.changes == ["plugin.video.umbrella new"]


def test_inconclusive_dependency_zip_check_drops_nothing(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    net = make_net(feed=((UMB, "6.8.04", [("lib.x", None, False)]), ("lib.x", "1.0")),
                   unknown={("lib.x", "1.0")})
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04", "lib.x": "1.0"}
    assert not any("dropped" in p for p in report.problems)


def test_inconclusive_check_of_new_dependency_never_drops_its_dependent(tmp_path):
    # Fix wave, concern 1: an unknown check must not let I3 drop the addon that needs
    # the dependency's new version.
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03", [("lib.x", "1.0", False)]),
                                              ("lib.x", "1.0"))))
    net = make_net(feed=((UMB, "6.8.04", [("lib.x", "1.1", False)]), ("lib.x", "1.1")),
                   unknown={("lib.x", "1.1")})
    net.ok_urls.add(umb_zip("lib.x", "1.0"))
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04", "lib.x": "1.1"}
    assert "lib.x 1.1: zip check inconclusive, kept 1.1" in report.problems
    assert not any("dropped" in p for p in report.problems)
    assert report.changes == ["lib.x 1.0 → 1.1", "plugin.video.umbrella 6.8.03 → 6.8.04"]


def test_missing_zip_keeps_previous_version_when_its_check_is_inconclusive(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03"),)))
    net = make_net(feed=((UMB, "6.8.04"),), missing={(UMB, "6.8.04")})
    net.unknown_urls.add(umb_zip(UMB, "6.8.03"))
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {UMB: "6.8.03"}
    assert "plugin.video.umbrella 6.8.04: zip missing, kept 6.8.03 " \
        "(its zip check inconclusive)" in report.problems
    assert not any("dropped" in p for p in report.problems)


def test_missing_zip_is_still_dropped_when_previous_zip_is_missing_too(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03"),)))
    net = make_net(feed=((UMB, "6.8.04"),), missing={(UMB, "6.8.04")})
    net.missing_urls.add(umb_zip(UMB, "6.8.03"))
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {}
    assert "plugin.video.umbrella: zip missing, dropped" in report.problems
    assert report.changes == ["plugin.video.umbrella removed"]


# I3: dependency consistency, to a fixed point, after the zip check

def test_kept_older_dependency_below_requirement_drops_dependent(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03", [("lib.x", "1.0", False)]),
                                              ("lib.x", "1.0"))))
    net = make_net(feed=((UMB, "6.8.04", [("lib.x", "1.1", False)]), ("lib.x", "1.1")),
                   missing={("lib.x", "1.1")})
    net.ok_urls.add(umb_zip("lib.x", "1.0"))
    report = run_update(cfg, hub, root, net)
    assert "lib.x 1.1: zip missing, kept 1.0" in report.problems
    assert "plugin.video.umbrella: dropped (needs lib.x >= 1.1, not available)" \
        in report.problems
    assert versions(hub, UMB_DIR) == {"lib.x": "1.0"}


def test_kept_older_pick_whose_requirement_was_not_placed_is_dropped(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03", [("lib.old", None, False)]),
                                              ("lib.old", "1.0"))))
    net = make_net(feed=((UMB, "6.8.04"),), missing={(UMB, "6.8.04")})
    net.ok_urls.add(umb_zip(UMB, "6.8.03"))
    report = run_update(cfg, hub, root, net)
    assert "plugin.video.umbrella 6.8.04: zip missing, kept 6.8.03" in report.problems
    assert "plugin.video.umbrella: dropped (needs lib.old, not available)" in report.problems
    assert versions(hub, UMB_DIR) == {}


def test_kept_older_pick_requirement_satisfied_by_official(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    req = [("script.module.requests", "2.19.1", False)]
    run_update(cfg, hub, root, make_net(feed=((UMB, "6.8.03", req),)))
    net = make_net(feed=((UMB, "6.8.04"),), missing={(UMB, "6.8.04")})
    net.ok_urls.add(umb_zip(UMB, "6.8.03"))
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {UMB: "6.8.03"}
    assert not any("dropped" in p for p in report.problems)


def test_kept_older_pick_requirement_official_too_old_is_dropped(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    req = [("script.module.requests", "2.40.0", False)]
    # Written by hand: the resolver would never place it, the old index could hold it.
    os.makedirs(os.path.join(hub, UMB_DIR))
    with open(index_path(hub, UMB_DIR), "wb") as f:
        f.write(render_index(parse_index(index_xml(addon_xml(UMB, "6.8.03", req))).values()))
    net = make_net(feed=((UMB, "6.8.04"),), missing={(UMB, "6.8.04")})
    net.ok_urls.add(umb_zip(UMB, "6.8.03"))
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {}
    assert "plugin.video.umbrella: dropped " \
        "(needs script.module.requests >= 2.40.0, not available)" in report.problems


def test_dependency_in_a_failed_sources_kept_index_counts_as_available(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(UMBRELLA, LIBS))
    first = make_net(feed=((UMB, "6.8.03", [(LIB, "1.0", False)]),))
    first.pages[LIBS_INFO] = index_xml(addon_xml(LIB, "1.0"))
    first.ok_urls.add(LIBS_DATA + "%s/%s-1.0.zip" % (LIB, LIB))
    run_update(cfg, hub, root, first)
    assert versions(hub, LIBS_DIR) == {LIB: "1.0"}
    net = make_net(feed=((UMB, "6.8.04", [(LIB, "1.0", False)]),), missing={(UMB, "6.8.04")})
    net.ok_urls.add(umb_zip(UMB, "6.8.03"))
    report = run_update(cfg, hub, root, net)  # libs feed gone: source fails
    assert report.failed_sources == ["libs"]
    assert versions(hub, LIBS_DIR) == {LIB: "1.0"}
    assert versions(hub, UMB_DIR) == {UMB: "6.8.03"}
    assert not any("dropped" in p for p in report.problems)


# I4: a failed source repairs broken files, never readable content

def test_failed_source_repairs_stale_md5_and_keeps_index_bytes(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    run_update(cfg, hub, root, make_net())
    before = read_bytes(index_path(hub, UMB_DIR))
    with open(index_path(hub, UMB_DIR) + ".md5", "w") as f:
        f.write("0" * 32)
    net = make_net(feed=((UMB, "6.8.05"),))
    del net.pages[UMB_INFO]
    report = run_update(cfg, hub, root, net)
    assert read_bytes(index_path(hub, UMB_DIR)) == before
    assert read_bytes(index_path(hub, UMB_DIR) + ".md5") == \
        hashlib.md5(before).hexdigest().encode("ascii")
    assert report.failed_sources == ["umbrella"]
    assert report.changed_dirs == [UMB_DIR]
    assert report.changes == []


def test_failed_source_writes_missing_md5_of_readable_index(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    os.makedirs(os.path.join(hub, UMB_DIR))
    hand = index_xml(addon_xml(UMB, "6.8.01"))  # readable, not in canonical form
    with open(index_path(hub, UMB_DIR), "wb") as f:
        f.write(hand)
    net = make_net()
    del net.pages[UMB_INFO]
    report = run_update(cfg, hub, root, net)
    assert read_bytes(index_path(hub, UMB_DIR)) == hand
    assert read_bytes(index_path(hub, UMB_DIR) + ".md5") == \
        hashlib.md5(hand).hexdigest().encode("ascii")
    assert report.changed_dirs == [UMB_DIR]
    assert report.changes == []


def test_failing_source_files_stay_identical_while_others_are_rewritten(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(UMBRELLA, TIKIPETER))
    run_update(cfg, hub, root, make_net(fen="4.0.50"))
    umb = [index_path(hub, UMB_DIR), index_path(hub, UMB_DIR) + ".md5"]
    for p in umb:
        os.utime(p, ns=(1000000000, 1000000000))
    before = [(read_bytes(p), os.stat(p).st_mtime_ns) for p in umb]
    fen_before = read_bytes(index_path(hub, FEN_DIR))
    net = make_net(feed=((UMB, "6.8.05"),), fen="4.0.51")
    net.pages[UMB_INFO] = b"<html>502</html>"
    report = run_update(cfg, hub, root, net)
    assert report.failed_sources == ["umbrella"]
    assert [(read_bytes(p), os.stat(p).st_mtime_ns) for p in umb] == before
    assert read_bytes(index_path(hub, FEN_DIR)) != fen_before
    assert versions(hub, FEN_DIR) == {FEN: "4.0.51"}
    assert report.changed_dirs == [FEN_DIR]
    assert report.changes == ["plugin.video.fen 4.0.50 → 4.0.51"]


# I6: released but no longer configured dirs get an empty valid index

def test_released_but_unconfigured_dir_is_emptied(tmp_path):
    gone = "gone-main-omega"
    cfg, _, root, hub = env(tmp_path, released=(UMB_DIR, gone))
    os.makedirs(os.path.join(hub, gone))
    with open(index_path(hub, gone), "wb") as f:
        f.write(index_xml(addon_xml("plugin.video.gone", "1.0")))
    report = run_update(cfg, hub, root, make_net())
    data = read_bytes(index_path(hub, gone))
    assert data == render_index([])
    assert read_bytes(index_path(hub, gone) + ".md5") == md5_hex(data).encode("ascii")
    assert report.emptied == [gone]
    assert report.changes == ["gone-main-omega: emptied (not configured)",
                              "plugin.video.umbrella new"]
    assert report.changed_dirs == [UMB_DIR, gone]
    assert report.unreleased == []
    section = render_summary(report).split("### Released but not configured (emptied)", 1)[1]
    assert section.split("###", 1)[0].strip() == "- gone-main-omega"
    assert "gone-main-omega: emptied (not configured)" in commit_message(report)

    again = run_update(cfg, hub, root, make_net())
    assert again.emptied == [gone]
    assert again.changes == []
    assert again.changed_dirs == []


def test_released_but_unconfigured_dir_without_files_gets_them(tmp_path):
    gone = "gone-main-omega"
    cfg, _, root, hub = env(tmp_path, released=(UMB_DIR, gone))
    report = run_update(cfg, hub, root, make_net())
    assert read_bytes(index_path(hub, gone)) == render_index([])
    assert commit_message(report).splitlines()[0] == "hub: 2 changes"


def test_released_dir_with_unusable_name_is_not_written(tmp_path):
    cfg, _, root, hub = env(tmp_path, released=(UMB_DIR, ".."))
    report = run_update(cfg, hub, root, make_net())
    assert not os.path.exists(os.path.join(root, "addons.xml"))
    assert report.emptied == []
    assert any("'..'" in p and "not written" in p for p in report.problems)


def test_every_released_dir_has_a_valid_index_and_md5_after_a_mixed_run(tmp_path):
    """Kodi 21.3/22 fail the refresh of the WHOLE repository addon (the wizard included)
    if any <dir>'s index or checksum can't be fetched or parsed."""
    configured = [UMB_DIR, "umbrella-omega-piers", FEN_DIR, "tikipeter-main-piers",
                  LIBS_DIR, "libs-main-piers"]
    unconfigured = ["gone-main-omega", "old-main-piers"]
    cfg, _, root, hub = env(tmp_path, sources=(UMBRELLA, TIKIPETER, LIBS),
                            tiers=("omega", "piers"), released=configured + unconfigured)
    assert sorted(d.name for d in hub_dirs(cfg)) == sorted(configured)
    first = make_net(fen="4.0.50")
    first.pages[LIBS_INFO] = index_xml(addon_xml(LIB, "1.0"))
    first.ok_urls.add(LIBS_DATA + "%s/%s-1.0.zip" % (LIB, LIB))
    run_update(cfg, hub, root, first)

    # Breakage before the second run.
    for name, junk in ((FEN_DIR, b"<addons><addon"), (UMB_DIR, b"\x00\x01 not xml")):
        with open(index_path(hub, name), "wb") as f:
            f.write(junk)
    os.remove(index_path(hub, "libs-main-piers") + ".md5")
    with open(index_path(hub, "libs-main-omega") + ".md5", "w") as f:
        f.write("f" * 32)
    os.makedirs(os.path.join(hub, "old-main-piers"), exist_ok=True)
    with open(index_path(hub, "old-main-piers"), "wb") as f:
        f.write(b"<html>gone</html>")

    net = make_net(fen="4.0.51")  # serves no libs feed: libs fails (md5s stale, missing)
    net.folders.clear()            # tikipeter fails (its omega index is unreadable)
    report = run_update(cfg, hub, root, net)  # umbrella is healthy (its index was junk)
    assert sorted(report.failed_sources) == ["libs", "tikipeter"]
    assert report.emptied == unconfigured

    with open(os.path.join(root, "repo", "repository.vagval", "addon.xml"), "rb") as f:
        released = released_dirs(f.read(), HUB)
    assert released == set(configured + unconfigured)
    for name in sorted(released):
        data = read_bytes(index_path(hub, name))
        validate_index(data)
        parse_index(data)
        assert read_bytes(index_path(hub, name) + ".md5").decode("ascii") == md5_hex(data), name
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04"}
    assert versions(hub, LIBS_DIR) == {LIB: "1.0"}
    assert versions(hub, FEN_DIR) == {}
    assert versions(hub, "tikipeter-main-piers") == {FEN: "4.0.50"}


# ---------------------------------------------------------------- per-source User-Agent


def test_source_user_agent_is_used_for_its_index_and_zip_checks(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(dict(UMBRELLA, user_agent=KODI_UA), LIBS))
    net = make_net()
    lib_zip = LIBS_DATA + "%s/%s-1.0.zip" % (LIB, LIB)
    net.pages[LIBS_INFO] = index_xml(addon_xml(LIB, "1.0"))
    net.ok_urls.add(lib_zip)
    report = run_update(cfg, hub, root, net)
    assert report.problems == []
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04"}
    assert versions(hub, LIBS_DIR) == {LIB: "1.0"}
    assert sorted(net.agents) == sorted([
        ("fetch", OFFICIAL["omega"], None),
        ("fetch", UMB_INFO, KODI_UA),
        ("fetch", LIBS_INFO, None),
        ("check", umb_zip(UMB, "6.8.04"), KODI_UA),
        ("check", lib_zip, None)])


def test_folder_source_user_agent_is_used_for_its_zip(tmp_path):
    cfg, _, root, hub = env(tmp_path, sources=(dict(TIKIPETER, user_agent=KODI_UA),))
    net = make_net(fen="4.0.50")
    run_update(cfg, hub, root, net)
    assert versions(hub, FEN_DIR) == {FEN: "4.0.50"}
    assert ("fetch", fen_zip("4.0.50"), KODI_UA) in net.agents
    assert ("check", fen_zip("4.0.50"), KODI_UA) in net.agents


def test_picked_repository_addon_is_listed_with_its_dirs(tmp_path):
    # Developers' repository addons (xbmc.addon.repository) have no requires.
    repo_xml = (b'<addon id="repository.dev" version="2.0.2" name="Dev" provider-name="t">'
                b'<extension point="xbmc.addon.repository" name="Dev"><dir>'
                b'<info compressed="false">https://dev.example/addons.xml</info>'
                b'<checksum>https://dev.example/addons.xml.md5</checksum>'
                b'<datadir zip="true">https://dev.example/zips/</datadir></dir></extension>'
                b'<extension point="xbmc.addon.metadata"><summary>Dev</summary></extension>'
                b'</addon>')
    cfg, _, root, hub = env(tmp_path, sources=(dict(UMBRELLA, pick=[UMB, "repository.dev"]),))
    net = make_net()
    net.pages[UMB_INFO] = index_xml(addon_xml(UMB, "6.8.04"), repo_xml)
    net.ok_urls.add(umb_zip("repository.dev", "2.0.2"))
    report = run_update(cfg, hub, root, net)
    assert report.problems == []
    assert versions(hub, UMB_DIR) == {UMB: "6.8.04", "repository.dev": "2.0.2"}
    entry = parse_index(read_bytes(index_path(hub, UMB_DIR)))["repository.dev"]
    d = entry.element.find("./extension[@point='xbmc.addon.repository']/dir")
    assert d.findtext("info") == "https://dev.example/addons.xml"
    assert d.findtext("checksum") == "https://dev.example/addons.xml.md5"
    assert d.findtext("datadir") == "https://dev.example/zips/"


# ---------------------------------------------------------------- never-listed / repository deps

def test_update_never_lists_a_repository_addon_that_a_pick_imports(tmp_path):
    cfg, _, root, hub = env(tmp_path)
    net = make_net(feed=((UMB, "6.8.04", [("repository.umbrella", None, False)]),
                         ("repository.umbrella", "2.2.6")))
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {}
    assert report.problems == [
        "omega: repository.umbrella refused: a repository addon is listed only as an "
        "explicit pick",
        "omega: dropped plugin.video.umbrella (needs repository.umbrella, a repository "
        "addon nobody picks)"]


def test_update_never_lists_a_never_listed_dependency(tmp_path):
    cfg, _, root, hub = env(tmp_path, never=["script.module.gearsscrapers"])
    net = make_net(feed=((UMB, "6.8.04", [("script.module.gearsscrapers", None, False)]),
                         ("script.module.gearsscrapers", "1.7.6")))
    report = run_update(cfg, hub, root, net)
    assert versions(hub, UMB_DIR) == {}
    assert report.problems == [
        "omega: script.module.gearsscrapers refused: on the never list",
        "omega: dropped plugin.video.umbrella (needs script.module.gearsscrapers, which is "
        "on the never list)"]


def test_main_exits_2_when_a_pick_is_on_the_never_list(tmp_path, capsys):
    path = write_config(tmp_path, (UMBRELLA,), ("omega",), never=[UMB])
    root = setup_root(tmp_path)
    rc = main(["update", "--sources", path, "--hub", os.path.join(root, "hub"),
               "--repo-root", root])
    assert rc == 2
    assert "never" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(root, "hub"))


def test_zip_check_of_a_shared_zip_url_runs_once_per_user_agent(tmp_path):
    # Two sources on one datadir: srca (Kodi 21 only) and srcb (Kodi 22+) both pull
    # script.module.dep from it, each with its own User-Agent. The host answers only
    # srcb's: the check of srca must not be reused for srcb.
    shared = "https://shared.example/zips/"
    dep = "script.module.dep"
    srca = {"name": "srca", "kind": "feed", "pick": ["plugin.a"], "user_agent": "UA-A",
            "dirs": [{"name": "main", "info": "https://shared.example/a.xml",
                      "datadir": shared, "maxversion": "21.89.99"}]}
    srcb = {"name": "srcb", "kind": "feed", "pick": ["plugin.b"], "user_agent": "UA-B",
            "dirs": [{"name": "main", "info": "https://shared.example/b.xml",
                      "datadir": shared, "minversion": "21.90.0"}]}
    cfg, _, root, hub = env(tmp_path, sources=(srca, srcb), tiers=("omega", "piers"))

    def zip_url(addon_id):
        return "%s%s/%s-1.0.zip" % (shared, addon_id, addon_id)

    class ByAgent(FakeNet):
        def url_status(self, url, user_agent=None):
            FakeNet.url_status(self, url, user_agent)
            return "ok" if url != zip_url(dep) or user_agent == "UA-B" else "missing"

    pages = {u: index_xml(addon_xml("script.module.requests", "2.31.0"))
             for u in OFFICIAL.values()}
    pages["https://shared.example/a.xml"] = index_xml(
        addon_xml("plugin.a", "1.0", [(dep, None, False)]), addon_xml(dep, "1.0"))
    pages["https://shared.example/b.xml"] = index_xml(
        addon_xml("plugin.b", "1.0", [(dep, None, False)]), addon_xml(dep, "1.0"))
    net = ByAgent(pages)
    report = run_update(cfg, hub, root, net)
    checks = [(url, ua) for kind, url, ua in net.agents if kind == "check"]
    assert checks.count((zip_url(dep), "UA-A")) == 1
    assert checks.count((zip_url(dep), "UA-B")) == 1
    assert versions(hub, "srca-main-omega") == {}
    assert versions(hub, "srcb-main-piers") == {"plugin.b": "1.0", dep: "1.0"}
    assert "script.module.dep: zip missing, dropped" in report.problems
