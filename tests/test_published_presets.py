import json
import os

from helpers import read
from vagval.core.presets import find_preset, parse_presets
from vagval.core.versions import kodi_range_for_major

import hub_fakes  # noqa: F401  (puts tools/ on sys.path)
import check_presets
from presetlib.exclude import excluded_settings, read_exclude

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_published_presets_parse_with_no_problems():
    presets, problems = parse_presets(read(os.path.join(ROOT, "presets", "presets.json")))
    p = find_preset(presets, "vagval-confluence")
    assert problems == [] and p.skin.id == "skin.confluence" and (p.kodi_min, p.kodi_max) == kodi_range_for_major(21)


def test_categories_cover_the_hub_video_and_subtitle_picks():
    cats = json.loads(read(os.path.join(ROOT, "presets", "categories.json")))
    picks = {i for s in json.loads(read(os.path.join(ROOT, "hub", "sources.json")))["sources"] for i in s["pick"]}
    assert cats["categories"] == ["live", "series", "movies", "sports", "kids", "subtitles", "tools"]
    assert {i for i in picks if not i.startswith(("script.module.", "repository."))} <= set(cats["addons"])


def test_bundled_presets_copy_parses():
    assert parse_presets(read(os.path.join(ROOT, "matrix", "plugin.program.vagval", "resources", "presets.json")))[1] == []


def test_exclude_file_lists_the_internal_flags():
    ex = read_exclude(os.path.join(ROOT, "presets", "exclude.json"))
    flags = {"umbrella.colorSet": "1", "umbrella.colorSecond": "1", "umbrella.colorbuttonset": "1",
             "umbrella.externalWarning": "1", "firsttimerun": "1", "highlight.color": "1"}
    assert excluded_settings(ex, "plugin.video.umbrella", flags) == [
        "plugin.video.umbrella:firsttimerun", "plugin.video.umbrella:umbrella.colorSecond",
        "plugin.video.umbrella:umbrella.colorSet", "plugin.video.umbrella:umbrella.colorbuttonset",
        "plugin.video.umbrella:umbrella.externalWarning"]
    assert excluded_settings(ex, "skin.confluence", flags) == ["skin.confluence:firsttimerun"]


def test_check_presets_passes_offline_on_the_published_files():
    assert check_presets.main(["--repo-root", ROOT, "--offline"]) == 0


def test_the_first_preset_replaces_the_old_alivegr():
    """Spec §6.2: plugin.video.alivegr replaces the old plugin.video.AliveGR, in the published and the bundled copy."""
    for path in (("presets", "presets.json"), ("matrix", "plugin.program.vagval", "resources", "presets.json")):
        presets, problems = parse_presets(read(os.path.join(ROOT, *path)))
        alivegr = next(a for a in find_preset(presets, "vagval-confluence").addons if a.id == "plugin.video.alivegr")
        assert problems == [] and alivegr.replaces == ("plugin.video.AliveGR",), path


def test_every_published_preset_addon_has_a_name():
    """The checklist and the questions name each addon: the maker takes it from the owner's addon.xml."""
    for path in (("presets", "presets.json"), ("matrix", "plugin.program.vagval", "resources", "presets.json")):
        presets, problems = parse_presets(read(os.path.join(ROOT, *path)))
        unnamed = [(p.id, a.id) for p in presets for a in p.addons if not a.name.strip()]
        assert problems == [] and presets and unnamed == [], path
