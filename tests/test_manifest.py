import json

import pytest

from vagval.core.manifest import Manifest, ManifestError, dump_manifest, load_manifest


def sample_manifest(**kw):
    data = dict(
        kind="backup",
        id="main",
        version="1.2.0",
        kodi_min="21.0.0",
        kodi_max="21.89.99",
        skin="skin.estuary",
        binary_addons=["inputstream.adaptive"],
        enable=["plugin.video.seren"],
        origins={"plugin.video.seren": "repository.vagval"},
        settings={"lookandfeel.skin": "skin.estuary"},
        repositories=["repository.vagval"],
        name="Main build",
    )
    data.update(kw)
    return Manifest(**data)


def doc(**overrides):
    """A valid manifest document as a dict; None removes a key."""
    out = {
        "schema": 1,
        "kind": "backup",
        "id": "main",
        "name": "Main build",
        "version": "1.2.0",
        "kodi": {"min": "21.0.0", "max": "21.89.99"},
        "skin": "skin.estuary",
        "binary_addons": ["inputstream.adaptive"],
        "enable": ["plugin.video.seren"],
        "origins": {"plugin.video.seren": "repository.vagval"},
        "settings": {"lookandfeel.skin": "skin.estuary"},
        "repositories": ["repository.vagval"],
    }
    out.update(overrides)
    return {k: v for k, v in out.items() if v is not None}


def dump(**overrides):
    return json.dumps(doc(**overrides)).encode("utf-8")


def test_round_trip():
    m = sample_manifest()
    assert load_manifest(dump_manifest(m)) == m


def test_round_trip_backup_with_unicode_name():
    m = sample_manifest(kind="backup", name="Αντίγραφο ασφαλείας")
    assert load_manifest(dump_manifest(m)) == m


def test_dump_uses_documented_shape():
    assert json.loads(dump_manifest(sample_manifest()).decode("utf-8")) == doc()


def test_dump_ends_with_newline_and_is_stable():
    data = dump_manifest(sample_manifest())
    assert data.endswith(b"\n")
    assert dump_manifest(load_manifest(data)) == data


def test_loads_documented_json():
    assert load_manifest(dump()) == sample_manifest()


def test_name_is_optional_and_defaults_to_empty():
    assert load_manifest(dump(name=None)).name == ""


def test_accepts_utf8_bom():
    assert load_manifest(b"\xef\xbb\xbf" + dump()) == sample_manifest()


def test_ignores_unknown_keys():
    assert load_manifest(dump(future_field=[1, 2])) == sample_manifest()


@pytest.mark.parametrize("kind", ["theme", "build"])
def test_rejects_unknown_kind(kind):
    with pytest.raises(ManifestError):
        load_manifest(dump(kind=kind))


def test_rejects_non_string_setting():
    with pytest.raises(ManifestError):
        load_manifest(dump(settings={"a": 1}))


def test_rejects_missing_field():
    with pytest.raises(ManifestError):
        load_manifest(b'{"schema": 1, "kind": "backup"}')


@pytest.mark.parametrize("key", ["schema", "kind", "id", "version", "kodi", "skin", "binary_addons", "enable", "origins", "settings", "repositories"])
def test_rejects_each_missing_required_key(key):
    with pytest.raises(ManifestError):
        load_manifest(dump(**{key: None}))


@pytest.mark.parametrize("schema", [2, 0, "1", True, None])
def test_rejects_unsupported_schema(schema):
    with pytest.raises(ManifestError):
        load_manifest(dump(schema=schema))


@pytest.mark.parametrize("kodi", [{"min": "21.0.0"}, {"max": "21.89.99"}, {"min": "", "max": "21.89.99"}, {"min": 21, "max": "21.89.99"}, "21", None])
def test_rejects_bad_kodi_range(kodi):
    with pytest.raises(ManifestError):
        load_manifest(dump(kodi=kodi))


@pytest.mark.parametrize("key", ["id", "version"])
@pytest.mark.parametrize("value", ["", "   ", 7, None, ["x"]])
def test_rejects_blank_or_non_string_identity(key, value):
    with pytest.raises(ManifestError):
        load_manifest(dump(**{key: value}))


@pytest.mark.parametrize("key", ["binary_addons", "enable", "repositories"])
@pytest.mark.parametrize("value", ["a", ["a", 1], [None], {"a": "b"}])
def test_rejects_bad_string_lists(key, value):
    with pytest.raises(ManifestError):
        load_manifest(dump(**{key: value}))


@pytest.mark.parametrize("key", ["origins", "settings"])
@pytest.mark.parametrize("value", [["a"], {"a": None}, {"a": ["b"]}, "a"])
def test_rejects_bad_string_maps(key, value):
    with pytest.raises(ManifestError):
        load_manifest(dump(**{key: value}))


def test_rejects_non_string_name():
    with pytest.raises(ManifestError):
        load_manifest(dump(name=5))


@pytest.mark.parametrize("data", [b"", b"not json", b"\xff\xfe", b"[1, 2]", b"null", b'"x"'])
def test_rejects_garbage_documents(data):
    with pytest.raises(ManifestError):
        load_manifest(data)
