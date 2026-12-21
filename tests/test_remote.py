import json

from helpers import FailingFS, read

from vagval.core.download import DownloadError
from vagval.core.fs import LocalFS
from vagval.core.remote import load_document


def parse_json(b):
    return json.loads(b.decode("utf-8"))


def boom(reason):
    raise DownloadError(reason)


def test_fetched_document_is_parsed_and_cached(tmp_path):
    cache = str(tmp_path / "cache" / "x.json")
    assert load_document(LocalFS(), lambda: b'{"a": 1}', parse_json, cache, None) == ({"a": 1}, "network", "")
    assert read(cache) == b'{"a": 1}'


def test_network_failure_uses_the_cache(tmp_path):
    cache = tmp_path / "x.json"
    cache.write_bytes(b'{"a": 2}')
    got = load_document(LocalFS(), lambda: boom("network"), parse_json, str(cache), None)
    assert got == ({"a": 2}, "cache", "network")


def test_oserror_counts_as_network(tmp_path):
    def fail():
        raise OSError("down")

    got = load_document(LocalFS(), fail, parse_json, str(tmp_path / "none"), None)
    assert got == (None, "", "network")


def test_captive_portal_html_falls_back_to_cache_and_keeps_it(tmp_path):  # Review Focus 2
    cache = tmp_path / "x.json"
    cache.write_bytes(b'{"a": 2}')
    got = load_document(LocalFS(), lambda: b"<html>Log in to the Wi-Fi</html>", parse_json, str(cache), None)
    assert got == ({"a": 2}, "cache", "invalid")
    assert cache.read_bytes() == b'{"a": 2}'


def test_html_is_never_cached_when_there_was_no_cache(tmp_path):
    cache = tmp_path / "x.json"
    got = load_document(LocalFS(), lambda: b"<html></html>", parse_json, str(cache), None)
    assert got == (None, "", "invalid")
    assert not cache.exists()


def test_no_cache_uses_the_bundled_copy(tmp_path):
    bundled = tmp_path / "b.json"
    bundled.write_bytes(b'{"a": 3}')
    got = load_document(LocalFS(), lambda: boom("http_404"), parse_json, str(tmp_path / "none.json"), str(bundled))
    assert got == ({"a": 3}, "bundled", "http_404")


def test_a_damaged_cache_is_skipped_for_the_bundled_copy(tmp_path):
    cache = tmp_path / "x.json"
    cache.write_bytes(b"{")
    bundled = tmp_path / "b.json"
    bundled.write_bytes(b'{"a": 3}')
    got = load_document(LocalFS(), lambda: boom("network"), parse_json, str(cache), str(bundled))
    assert got == ({"a": 3}, "bundled", "network")


def test_nothing_usable_returns_none(tmp_path):
    got = load_document(LocalFS(), lambda: boom("network"), parse_json, str(tmp_path / "c"), None)
    assert got == (None, "", "network")


def test_a_cache_that_cannot_be_written_still_returns_the_document(tmp_path):
    got = load_document(FailingFS(1), lambda: b'{"a": 1}', parse_json, str(tmp_path / "c"), None)
    assert got[:2] == ({"a": 1}, "network")
