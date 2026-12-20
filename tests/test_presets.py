import json

import pytest
from helpers import preset_dict

from vagval.core.presets import (
    SkinPart,
    PresetError,
    category_order,
    checklist_rows,
    dump_presets,
    find_update,
    install_order,
    installs,
    majors_with_presets,
    parse_presets,
    part_keys,
    preset_from_dict,
    presets_for_kodi,
    select_parts,
    ticked_from_rows,
)


def doc(*p):
    return json.dumps({"schema": 1, "presets": list(p)}, ensure_ascii=False).encode("utf-8")


def test_parse_reads_every_part():
    [p], problems = parse_presets(doc(preset_dict()))
    assert problems == []
    assert (p.id, p.version, p.kodi_min, p.kodi_max) == ("confluence-gr", "1.0.0", "21.0.0", "21.89.99")
    assert [a.id for a in p.addons] == ["plugin.video.alivegr", "plugin.video.umbrella", "service.subtitles.greeksubs"]
    assert p.addons[0].replaces == ("plugin.video.AliveGR",) and p.addons[1].label == "Umbrella"
    assert p.skin == SkinPart("skin.confluence", {"autoscroll": True, "homemenunoradiobutton": False})
    assert p.language["locale.language"] == "resource.language.el_gr"
    assert p.addon_layouts == {"plugin.video.umbrella": {"sources.timeout": "30", "appearance.theme": "1"}}


@pytest.mark.parametrize("data", [b"<html>login</html>", b"[]", b'{"schema": 2, "presets": []}', b'{"schema": 1}'])
def test_unusable_document_raises(data):
    with pytest.raises(PresetError):
        parse_presets(data)


def test_a_broken_preset_is_left_out_and_the_rest_kept():
    bad = preset_dict(id="bad")
    del bad["version"]
    presets, problems = parse_presets(doc(bad, preset_dict()))
    assert [p.id for p in presets] == ["confluence-gr"] and len(problems) == 1 and "bad" in problems[0]


def test_duplicate_preset_ids_keep_the_first():
    presets, problems = parse_presets(doc(preset_dict(), preset_dict(name="Again")))
    assert [p.name for p in presets] == ["Confluence GR"] and "duplicate" in problems[0]


@pytest.mark.parametrize("change, fragment", [
    ({"id": "Bad Id"}, "id"), ({"version": "1.x"}, "version"), ({"kodi": {"min": "21.0.0"}}, "kodi"),
    ({"addons": [{"id": "plugin.video.x"}]}, "category"),
    ({"addons": [{"id": "../x", "category": "live"}]}, "addon id"),
    ({"addons": [{"id": "a.b", "category": "live"}, {"id": "A.B", "category": "tools"}]}, "duplicate"),
    ({"addons": [{"id": "a.b", "category": "live", "replaces": ["a.b"]}]}, "replaces"),
    ({"skin": {"id": "plugin.video.x", "settings": {}}}, "skin"),
    ({"skin": {"id": "skin.x", "settings": {"a": 1}}}, "skin setting"),
    ({"language": {"locale.country": "Greece"}}, "locale.language"),
    ({"language": {"locale.language": "el"}}, "resource.language."),
    ({"subtitles": {"videoplayer.x": "1"}}, "subtitles"),
    ({"kodi_settings": {"audiooutput.audiodevice": "x"}}, "device or remote-access"),
    ({"kodi_settings": {"services.webserver": "true"}}, "device or remote-access"),
    ({"kodi_settings": {"lookandfeel.skin": "skin.x"}}, "skin part"),
    ({"kodi_settings": {"locale.language": "x"}}, "language part"),
    ({"addon_layouts": {"plugin.video.umbrella": {"a": 1}}}, "string"),
])
def test_invalid_presets_are_refused(change, fragment):
    with pytest.raises(PresetError) as exc:
        preset_from_dict(preset_dict(**change))
    assert fragment in str(exc.value)


@pytest.mark.parametrize("key", ['a)b', 'a,b', 'a"b', "a b", "", "ταινίες"])
def test_skin_setting_ids_that_could_break_a_builtin_are_refused(key):
    with pytest.raises(PresetError) as exc:
        preset_from_dict(preset_dict(skin={"id": "skin.confluence", "settings": {key: True}}))
    assert "skin setting id" in str(exc.value)


def test_round_trip_keeps_greek_text_and_types():
    raw = preset_dict(name="Ελληνικό", addons=[{"id": "plugin.video.umbrella", "category": "movies",
                      "login_hint": 'Άνοιξε Umbrella → Ρυθμίσεις, "Accounts"'}],
                      skin={"id": "skin.confluence", "settings": {"a": True, "b": "Ταινίες, (νέες)"}})
    p = preset_from_dict(raw)
    assert preset_from_dict(json.loads(dump_presets([p]).decode("utf-8"))["presets"][0]) == p
    assert "Ελληνικό".encode("utf-8") in dump_presets([p])


def test_presets_for_kodi_and_majors():
    p21 = preset_from_dict(preset_dict())
    p20 = preset_from_dict(preset_dict(id="old", kodi={"min": "20.0.0", "max": "20.89.99"}))
    assert presets_for_kodi([p21, p20], "21.3.0") == [p21] and majors_with_presets([p21, p20]) == [20, 21]


def test_find_update_only_for_a_newer_version_of_the_same_preset():
    p = preset_from_dict(preset_dict(version="1.0.10"))
    assert find_update([p], "confluence-gr", "1.0.9") == p
    assert find_update([p], "confluence-gr", "1.0.10") is None and find_update([p], "other", "0") is None


def test_part_keys_in_checklist_order():
    assert part_keys(preset_from_dict(preset_dict())) == [
        "addon:plugin.video.alivegr", "addon:plugin.video.umbrella", "addon:service.subtitles.greeksubs",
        "skin", "language", "subtitles", "kodi_settings", "layout:plugin.video.umbrella"]
    assert "skin" not in part_keys(preset_from_dict(preset_dict(skin=None)))


def test_select_parts_keeps_only_ticked():
    p = preset_from_dict(preset_dict())
    s = select_parts(p, {"skin", "layout:plugin.video.umbrella", "nonsense"})
    assert (s.id, s.version) == (p.id, p.version) and s.addons == () and s.skin == p.skin
    assert (s.language, s.subtitles, s.kodi_settings) == ({}, {}, {}) and list(s.addon_layouts) == ["plugin.video.umbrella"]


def test_install_order_language_then_skin_then_addons_by_category_appearance():
    p = preset_from_dict(preset_dict(addons=[{"id": "x.a", "category": "movies"}, {"id": "y.a", "category": "live"},
                                             {"id": "z.a", "category": "movies"}]))
    assert category_order(p) == ["movies", "live"]
    assert install_order(p) == ["resource.language.el_gr", "skin.confluence", "x.a", "z.a", "y.a"]


@pytest.mark.parametrize("language", ["resource.language.en_gb", "resource.language.en_GB"])
def test_installs_leave_out_the_english_that_comes_with_kodi(language):  # M8
    p = preset_from_dict(preset_dict(language={"locale.language": language}))
    assert install_order(p)[0] == language
    assert installs(p) == ["skin.confluence", "plugin.video.alivegr", "plugin.video.umbrella",
                           "service.subtitles.greeksubs"]  # fmt: skip
    assert installs(preset_from_dict(preset_dict())) == install_order(preset_from_dict(preset_dict()))


def test_checklist_rows_group_addons_under_category_rows():
    rows = checklist_rows(preset_from_dict(preset_dict()))
    assert [r.kind for r in rows] == ["category", "addon", "category", "addon", "category", "addon",
                                      "skin", "language", "subtitles", "kodi_settings", "layout"]
    assert (rows[0].key, rows[0].subject) == ("category:live", "live")
    assert (rows[1].key, rows[1].subject) == ("addon:plugin.video.alivegr", "AliveGR")
    assert rows[9].subject == "2" and rows[10].subject == "Umbrella"


def test_unticked_category_row_drops_its_whole_group():
    p = preset_from_dict(preset_dict())
    rows = checklist_rows(p)
    assert ticked_from_rows(rows, range(1, len(rows))) == set(part_keys(p)) - {"addon:plugin.video.alivegr"}


def test_ticked_category_row_keeps_individual_choices():
    p = preset_from_dict(preset_dict())
    rows = checklist_rows(p)
    assert "addon:plugin.video.alivegr" not in ticked_from_rows(rows, [0] + list(range(2, len(rows))))


def test_only_addon_rows_belong_to_a_category_group():
    rows = checklist_rows(preset_from_dict(preset_dict()))
    assert ticked_from_rows(rows, [8]) == {"subtitles"}
