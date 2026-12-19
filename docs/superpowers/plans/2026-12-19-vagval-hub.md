# VagVal Hub Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `repository.vagval` becomes "VagVal Hub". It lists chosen third-party Kodi addons through our own indexes, an hourly workflow keeps those indexes fresh, and every zip downloads straight from its developer.

**Architecture:**
- A stdlib-only Python tool, `tools/make_hub.py`, built on small modules in `tools/hublib/`.
- `update` reads `hub/sources.json` and the developers' feeds. It resolves picks plus dependencies against Kodi's official repo and writes `hub/<dir>/addons.xml(.md5)`.
- `release` (run by hand) rewrites `repo/repository.vagval/addon.xml` with one `<dir>` per hub dir.
- A GitHub workflow runs `update` hourly and commits only `hub/`.

**Tech Stack:** Python 3.8+ standard library (`urllib`, `xml.etree.ElementTree`, `gzip`, `zipfile`, `hashlib`, `dataclasses`), pytest, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-19-vagval-hub-design.md` (approved 2026-12-19). Background facts: `../ADDON-RESEARCH-2026-12-19.md` (from the repo root).

**Where to work:** the `vagval-hub` worktree at `/Users/vaggosval/claude_projects/kodi-repo/repo.vagval-hub`, branched from `main`. Never switch branches in `/Users/vaggosval/claude_projects/kodi-repo/repo.vagval`; another checkout uses it. Nothing is pushed by this plan.

**Test runner:** `main` has no test setup. Create a venv once:
```bash
python3 -m venv /private/tmp/claude-501/s/441692777493/scratchpad/hubvenv
/private/tmp/claude-501/s/441692777493/scratchpad/hubvenv/bin/pip install pytest
```
Then use `PY=/private/tmp/claude-501/s/441692777493/scratchpad/hubvenv/bin/python` and run tests as `$PY -m pytest tests/test_hub_*.py -q` from the worktree root.

## Global Constraints

- Python standard library only. Code must run on **Python 3.8**: use `typing.List/Dict/Optional`. No `str.removeprefix`, no `match`, no `X | Y` types.
- `update` writes **only under `hub/`**. It never runs `_repo_generator.py` and never touches `repo/`, `leia/` or `matrix/`.
- Kodi tiers, as internal `xbmc.addon` versions, each mapped to one official index:
  - `nexus`: minversion `19.90.0`, maxversion `20.89.99`. Official index `https://mirrors.kodi.tv/addons/nexus/addons.xml.gz`.
  - `omega`: minversion `20.90.0`, maxversion `21.89.99`. Official index `https://mirrors.kodi.tv/addons/omega/addons.xml.gz`.
  - `piers`: minversion `21.90.0`, no maxversion. Official index `https://mirrors.kodi.tv/addons/piers/addons.xml.gz`.
- Hub index URLs: `https://vagval.com/repo.vagval/hub/<dir-name>/addons.xml` and `…/addons.xml.md5`. The md5 file holds only the hex digest.
- Hub dir name: `<source>-<sdir>-<tier>`. Source and sdir names match `^[a-z0-9]+$`.
- Hub `<dir>` elements carry `<info>`, `<checksum>`, `<datadir>`. Never `<hashes>`, and no `compressed`/`zip`/`verify` attributes.
- Repository addon: id `repository.vagval`, `name="VagVal Hub"`, repository extension `name="VagVal Hub"`, version **1.5**. Its own tier dirs are exactly those of wizard-v2's 1.5 (`git show wizard-v2:repo/repository.vagval/addon.xml`): `https://vagval.com/repo.vagval/{repo,leia,matrix}/zips/`.
- Built-in imports (`xbmc.*`, `kodi.*`) are never resolved or listed.
- Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **The owner's standing rule:** nothing is pushed, released or scheduled until the owner has seen it working in their own Kodi and said yes (Task 10).

## Review Focus

1. **A feed URL returns HTTP 200 with an HTML page** (GitHub Pages 404 page, Cloudflare challenge) instead of `addons.xml`. Expected: that source counts as failed, and its last good index stays byte-identical. Test: Task 3 (`test_parse_index_rejects_html`) and Task 7 (`test_failed_source_keeps_last_good`).
2. **A feed lists the same addon id more than once** with different versions (many feeds keep old versions). Expected: the highest Kodi version wins. Test: Task 3 (`test_parse_index_keeps_highest_duplicate`).
3. **A folder holds zips whose names sort wrongly as text** (`4.0.9` vs `4.0.50`), or other files (`.md5`, other addons, `plugin.video.fen-4.0.50 (1).zip`). Expected: pick the highest Kodi version among exact `<id>-<version>.zip` names only. Test: Task 3 (`test_newest_zip_numeric_and_filters`).
4. **Greek text and a UTF-8 BOM** in an upstream `addon.xml` (Twilight0, Seriesly). Expected: our index round-trips them as UTF-8 and stays byte-stable across runs. Test: Task 5 (`test_render_index_greek_and_bom_stable`).
5. **A dependency cycle** (A requires B, B requires A), and the same dependency reached by two picks. Expected: resolution terminates and the dependency is listed once. Test: Task 4 (`test_resolve_cycle_and_shared_dep`).

---

## File Structure

| File | Responsibility |
|---|---|
| `tools/hublib/__init__.py` | empty package marker |
| `tools/hublib/kodiversion.py` | Kodi version ordering and range math |
| `tools/hublib/config.py` | load and validate `hub/sources.json`; compute hub dirs |
| `tools/hublib/feeds.py` | parse indexes, `addon.xml` and zips; pick newest folder zip; the real network client `Net` |
| `tools/hublib/resolve.py` | picks + dependency closure + id guard, per tier |
| `tools/hublib/index.py` | render, validate, read and write `hub/<dir>/addons.xml(.md5)` |
| `tools/hublib/repoaddon.py` | render `repository.vagval`'s addon.xml with hub dirs |
| `tools/make_hub.py` | CLI: `update`, `release`; run orchestration, summary, commit message |
| `hub/sources.json` | the hand-edited source list |
| `hub/<dir>/addons.xml(.md5)` | generated indexes |
| `tests/hub_fakes.py` | `FakeNet` and fixture builders shared by hub tests |
| `tests/test_hub_*.py` | one test file per module |
| `.github/workflows/hub.yml` | tests on push; hourly `update`, gated by a repo variable |
| `README.md` | a short "VagVal Hub" section: install URL, how to add an addon or a source |

Tests import the package with `sys.path.insert(0, <repo>/tools)` at the top of `tests/hub_fakes.py`. Every test file imports `hub_fakes` first. Do not add a `tests/conftest.py`, because wizard-v2 brings its own.

---

### Task 1: Kodi version ordering

**Files:**
- Create: `tools/hublib/__init__.py`, `tools/hublib/kodiversion.py`, `tests/hub_fakes.py` (only the `sys.path` setup for now), `tests/test_hub_kodiversion.py`

**Interfaces:**
- Produces:
  - `compare(a: str, b: str) -> int`, returning -1, 0 or 1
  - `at_least(have: str, need: Optional[str]) -> bool` (True when `need` is None or `have >= need`)
  - `in_range(v: str, lo: Optional[str], hi: Optional[str]) -> bool` (inclusive; None means unbounded)
  - `overlap(lo1: Optional[str], hi1: Optional[str], lo2: Optional[str], hi2: Optional[str]) -> Optional[Tuple[Optional[str], Optional[str]]]` (intersection of two inclusive ranges, None if empty)

- [ ] **Step 1: Create the venv** (see "Test runner"). Write `tests/hub_fakes.py` with the `sys.path` insert of `<repo>/tools`.
- [ ] **Step 2: Write the failing tests** in `tests/test_hub_kodiversion.py`:
```python
from hub_fakes import *  # noqa: F401,F403  (path setup)
from hublib.kodiversion import compare, at_least, in_range, overlap

def test_compare_orders_like_kodi():
    assert compare("6.12.10", "6.12.9") == 1
    assert compare("4.0.50", "4.0.9") == 1
    assert compare("3.0.0~beta8", "3.0.0") == -1
    assert compare("3.0.0~beta8", "3.0.0~beta7") == 1
    assert compare("2.25.1+matrix.1", "2.25.1") == 1
    assert compare("21.90.902", "21.90.0") == 1
    assert compare("1.0.45", "1.0.45") == 0

def test_at_least_and_in_range():
    assert at_least("2.19.1", None)
    assert at_least("2.31.0", "2.19.1")
    assert not at_least("5.1.157", "5.1.210")
    assert in_range("21.3.0", "20.90.0", "21.89.99")
    assert not in_range("21.90.902", "20.90.0", "21.89.99")
    assert in_range("21.90.902", "21.90.0", None)

def test_overlap():
    assert overlap("19.8.0", "20.89.0", "20.90.0", "21.89.99") is None
    assert overlap(None, None, "20.90.0", "21.89.99") == ("20.90.0", "21.89.99")
    assert overlap("20.9.1", None, "19.90.0", "20.89.99") == ("20.9.1", "20.89.99")
    assert overlap("21.90.901", None, "21.90.0", None) == ("21.90.901", None)
```
- [ ] **Step 3: Run and see it fail.** Run `$PY -m pytest tests/test_hub_kodiversion.py -q`. Expected: ImportError / FAIL.
- [ ] **Step 4: Implement `tools/hublib/kodiversion.py`.** Use Debian-style ordering, which is what Kodi's `AddonVersion` uses:
  - Drop any `epoch:` prefix.
  - Split at the first `~`. A version without a `~` part sorts above the same version with one.
  - Compare the remaining text chunk by chunk, alternating non-digit and digit runs. Digit runs compare as integers. Non-digit runs compare character by character, with `~` below end-of-string, and end-of-string below anything else.
- [ ] **Step 5: Run and see it pass.** Run `$PY -m pytest tests/test_hub_kodiversion.py -q`. Expected: 3 passed.
- [ ] **Step 6: Commit.**
```bash
git add tools/hublib tests/hub_fakes.py tests/test_hub_kodiversion.py
git commit -m "hub: Kodi version ordering"
```

### Task 2: Sources config and hub dirs

**Files:**
- Create: `tools/hublib/config.py`, `tests/test_hub_config.py`, `tests/fixtures/hub/sources_small.json`

**Interfaces:**
- Consumes: `overlap` (Task 1)
- Produces (all `@dataclass(frozen=True)`):
  - `Tier(name: str, minversion: str, maxversion: Optional[str], official: str)`
  - `SourceDir(name: str, info: Optional[str], datadir: str, minversion: Optional[str], maxversion: Optional[str])`. `info` is None for folder sources.
  - `Source(name: str, kind: str, dirs: Tuple[SourceDir, ...], pick: Tuple[str, ...], exclude: Tuple[str, ...], github: Optional[str], folder: Optional[str])`. For `kind == "folder"`, `pick` has exactly one id and `dirs` has exactly one dir named `main`.
  - `HubDir(name: str, source: str, sdir: str, tier: str, minversion: str, maxversion: Optional[str], datadir: str)`
  - `Config(base_url: str, tiers: Tuple[Tier, ...], owners: Dict[str, str], overrides: FrozenSet[str], sources: Tuple[Source, ...])`
  - `class ConfigError(ValueError)`
  - `load_config(path: str) -> Config`
  - `hub_dirs(config: Config) -> List[HubDir]`

`sources.json` shape (schema 1):
```json
{"schema": 1,
 "base_url": "https://vagval.com/repo.vagval/hub/",
 "tiers": [{"name": "nexus", "minversion": "19.90.0", "maxversion": "20.89.99", "official": "https://mirrors.kodi.tv/addons/nexus/addons.xml.gz"}, "..."],
 "owners": {"script.module.resolveurl": "smrzips"},
 "overrides": [],
 "sources": [
   {"name": "umbrella", "kind": "feed", "pick": ["plugin.video.umbrella"], "exclude": ["plugin.video.youtube"],
    "dirs": [{"name": "omega", "info": "…/omega/zips/addons.xml", "datadir": "…/omega/zips/", "minversion": "20.90.0"}]},
   {"name": "tikipeter", "kind": "folder", "pick": ["plugin.video.fen"], "github": "Tikipeter/Tikipeter.github.io", "folder": "packages",
    "dirs": [{"name": "main", "datadir": "https://tikipeter.github.io/packages/"}]}
 ]}
```

- [ ] **Step 1: Write the failing tests.** Use a small fixture with two sources (one feed with dirs `nexus` 19.8.0–20.89.0 and `omega` 20.90.0+, one folder source) and the three tiers from Global Constraints.
```python
def test_load_config_reads_sources(small_config_path): ...
    # cfg.sources[0].pick == ("plugin.video.umbrella",); cfg.owners == {...}; cfg.base_url ends with "/"
def test_hub_dirs_split_by_tier(small_config):
    names = [d.name for d in hub_dirs(small_config)]
    assert names == ["umbrella-nexus-nexus", "umbrella-omega-omega", "umbrella-omega-piers",
                     "tikipeter-main-nexus", "tikipeter-main-omega", "tikipeter-main-piers"]
    d = hub_dirs(small_config)[1]
    assert (d.minversion, d.maxversion) == ("20.90.0", "21.89.99")
@pytest.mark.parametrize("mutation, message", [
    ("unknown kind", "kind"), ("pick in two sources", "plugin.video.umbrella"),
    ("owner names unknown source", "owners"), ("folder without github", "github"),
    ("bad source name 'Umbrella'", "name"), ("duplicate source name", "duplicate")])
def test_load_config_rejects(tmp_path, mutation, message):
    # write the mutated JSON, expect ConfigError whose str contains `message`
```
- [ ] **Step 2: Run and see them fail.** Run `$PY -m pytest tests/test_hub_config.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `tools/hublib/config.py`.** `load_config` validates everything in the parametrized test and normalizes `base_url` to end in `/`. `hub_dirs` loops sources → dirs → tiers in config order, and emits a `HubDir` wherever `overlap(dir range, tier range)` is not None, taking `minversion`/`maxversion` from the overlap.
- [ ] **Step 4: Run and see them pass.** Run `$PY -m pytest tests/test_hub_config.py -q`. Expected: all pass.
- [ ] **Step 5: Commit.** `git commit -m "hub: sources config and hub dirs"`, with the files listed above.

### Task 3: Feeds: parsing, folders, network client

**Files:**
- Create: `tools/hublib/feeds.py`, `tests/test_hub_feeds.py`
- Modify: `tests/hub_fakes.py` (add `addon_xml()`, `index_xml()`, `make_zip()`, `FakeNet`)

**Interfaces:**
- Consumes: `compare` (Task 1)
- Produces:
  - `@dataclass(frozen=True) Requirement(addon_id: str, version: Optional[str], optional: bool)`
  - `@dataclass AddonEntry(addon_id: str, version: str, element: ET.Element, requires: List[Requirement], path: Optional[str] = None)`. `element` never contains a `<path>` child; `path` carries it.
  - `class FeedError(Exception)`
  - `parse_index(data: bytes) -> Dict[str, AddonEntry]`:
    - gunzips when the data starts with the gzip magic `\x1f\x8b`, and strips a UTF-8 BOM;
    - requires an `<addons>` root, otherwise raises `FeedError`;
    - keeps the highest version per id;
    - moves a metadata `<path>` into `AddonEntry.path`.
  - `parse_addon_xml(data: bytes, path: Optional[str] = None) -> AddonEntry`
  - `newest_zip(filenames: Iterable[str], addon_id: str) -> Optional[Tuple[str, str]]`, returning `(filename, version)`. Only names matching exactly `<addon_id>-<version>.zip` count, where version is `[0-9][0-9A-Za-z.+~-]*`.
  - `addon_xml_from_zip(data: bytes, addon_id: str) -> bytes`, reading member `<addon_id>/addon.xml`. Raises `FeedError` if it is missing.
  - `class Net` with:
    - `fetch(url: str) -> bytes`: 30 s timeout, User-Agent `repo.vagval-hub`, raises `FeedError` on HTTP or URL errors;
    - `url_ok(url: str) -> bool`: HEAD following redirects; on 403/405 retry as GET with `Range: bytes=0-0`; True on 2xx;
    - `list_folder(github_repo: str, folder: str) -> List[str]`: GitHub contents API `https://api.github.com/repos/<repo>/contents/<folder>`, with header `Authorization: Bearer $GITHUB_TOKEN` when that env var is set; returns file names.
- `tests/hub_fakes.py` `FakeNet(pages: Dict[str, bytes], ok_urls: Set[str], folders: Dict[Tuple[str, str], List[str]])` has the same three methods. `fetch` raises `FeedError` for unknown URLs, and the instance records every `fetch` call in `.fetched`.

- [ ] **Step 1: Write the failing tests:**
```python
def test_parse_index_reads_requires_and_optional():
    data = index_xml(addon_xml("plugin.video.a", "1.0.0", requires=[("script.module.b", "2.0.0", False), ("plugin.video.youtube", None, True)]))
    e = parse_index(data)["plugin.video.a"]
    assert e.version == "1.0.0"
    assert e.requires == [Requirement("script.module.b", "2.0.0", False), Requirement("plugin.video.youtube", None, True)]

def test_parse_index_gzip_bom_and_path():
    raw = b"\xef\xbb\xbf" + index_xml(addon_xml("plugin.video.fen", "4.0.50", path="plugin.video.fen-4.0.50.zip"))
    e = parse_index(gzip.compress(raw))["plugin.video.fen"]
    assert e.path == "plugin.video.fen-4.0.50.zip"
    assert e.element.find(".//path") is None

def test_parse_index_rejects_html():
    with pytest.raises(FeedError):
        parse_index(b"<!DOCTYPE html><html><body>404</body></html>")

def test_parse_index_keeps_highest_duplicate():
    data = index_xml(addon_xml("x.y", "1.0.9"), addon_xml("x.y", "1.0.10"), addon_xml("x.y", "1.0.10~beta1"))
    assert parse_index(data)["x.y"].version == "1.0.10"

def test_newest_zip_numeric_and_filters():
    names = ["plugin.video.fen-4.0.9.zip", "plugin.video.fen-4.0.50.zip", "plugin.video.fen-4.0.50 (1).zip",
             "plugin.video.fen-4.0.50.zip.md5", "plugin.video.fenlight-9.9.9.zip", "fen_version"]
    assert newest_zip(names, "plugin.video.fen") == ("plugin.video.fen-4.0.50.zip", "4.0.50")
    assert newest_zip(["readme.md"], "plugin.video.fen") is None

def test_addon_xml_from_zip():
    z = make_zip({"plugin.video.fen/addon.xml": addon_xml("plugin.video.fen", "4.0.50")})
    assert parse_addon_xml(addon_xml_from_zip(z, "plugin.video.fen")).version == "4.0.50"
    with pytest.raises(FeedError):
        addon_xml_from_zip(make_zip({"other/addon.xml": b"<addon/>"}), "plugin.video.fen")
```
- [ ] **Step 2: Run and see them fail.** Run `$PY -m pytest tests/test_hub_feeds.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `tools/hublib/feeds.py`, and add the builders and `FakeNet` to `tests/hub_fakes.py`.** `addon_xml(id, version, requires=(), path=None, summary="")` returns the bytes of a minimal `<addon>` with an `xbmc.addon.metadata` extension. `index_xml(*addons)` wraps them in `<addons>`. `Net` is not unit-tested beyond import.
- [ ] **Step 4: Run and see them pass.** Run `$PY -m pytest tests/test_hub_feeds.py -q`. Expected: all pass.
- [ ] **Step 5: Commit.** `git commit -m "hub: feed parsing, folder zips, network client"`

### Task 4: Resolver

**Files:**
- Create: `tools/hublib/resolve.py`, `tests/test_hub_resolve.py`

**Interfaces:**
- Consumes: `Config`, `Tier`, `HubDir` (Task 2); `AddonEntry`, `Requirement` (Task 3); `at_least` (Task 1)
- Produces:
  - `@dataclass TierResult(placed: Dict[str, List[AddonEntry]], problems: List[str])`, where `placed` maps hub dir name to the entries for that dir's index, sorted by id
  - `resolve_tier(tier: Tier, config: Config, dirs: List[HubDir], feeds: Dict[str, Dict[str, AddonEntry]], official: Dict[str, str], own_ids: Set[str]) -> TierResult`
    - `dirs` are the hub dirs of this tier.
    - `feeds` maps each hub dir name to the upstream entries of that dir's source dir.
    - `official` maps id to version in the tier's official index.

Rules, from spec §6.2–6.4:
1. Each pick of each source is looked up across that source's hub dirs in this tier, taking the highest version. A pick missing from the source's feeds is a problem: `"{tier}: {pick} not found in {source}"`.
2. **Guard:** a pick or dependency in `own_ids` and not in `config.overrides` is dropped with problem `"{tier}: {id} refused: served by repository.vagval"`.
3. **Closure, per pick.** Walk non-optional requirements, skipping `xbmc.*`/`kodi.*`, using a visited set (cycles). For each dependency:
   - (a) If the id is in `official`: when `at_least(official[id], need)`, leave it to Kodi. Otherwise fail with `"needs {id} >= {need}, official has {v}"`.
   - (b) Else if `config.owners[id]` names a source: take it from that source's hub dirs in this tier.
   - (c) Else take it from the pick's own source, unless it is in that source's `exclude`.
   - (d) Else fail with `"unresolvable dependency {id}"`.

   A dependency whose best version doesn't satisfy `need` also fails. **Any failure drops the whole pick and places none of its dependencies.** The problem reads `"{tier}: dropped {pick} ({reason})"`.
4. An id is placed at most once per tier. If two sources would place the same dependency id and `owners` doesn't name one, keep the first placement and add problem `"{tier}: {id} offered by {s1} and {s2}; kept {s1}"`.
5. Picks are placed even when `official` has the id (spec §6.4, "Picks are different from dependencies").

- [ ] **Step 1: Write the failing tests:**
```python
def test_resolve_places_pick_and_same_source_dep(): ...
    # umbrella pick needs script.module.u (in umbrella feed, not official) -> both in "umbrella-omega-omega"
def test_resolve_official_dep_left_to_kodi(): ...
    # needs script.module.requests 2.19.1, official has 2.31.0 -> not placed, no problem
def test_resolve_official_too_old_drops_pick(): ...
    # needs script.module.resolveurl 5.1.210, official has 5.1.157 -> pick dropped,
    # problem contains "dropped plugin.video.alivegr" and "official has 5.1.157"
def test_resolve_owner_source_supplies_dep(): ...
    # twilight0 pick needs script.module.resolveurl (not official); owners -> smrzips; placed in smrzips dir, not twilight0's
def test_resolve_exclude_blocks_dep(): ...
    # umbrella pick requires plugin.video.youtube (non-optional, not official); umbrella excludes it -> pick dropped "unresolvable dependency plugin.video.youtube"
def test_resolve_guard_refuses_own_id_unless_override(): ...
    # pick plugin.video.fenlight with own_ids={"plugin.video.fenlight"} -> refused; with overrides={"plugin.video.fenlight"} -> placed
def test_resolve_pick_in_official_still_placed(): ...
    # pick service.subtitles.a4ksubtitles present in official -> placed
def test_resolve_cycle_and_shared_dep(): ...
    # picks p1 and p2 both need lib.c; lib.c needs lib.d; lib.d needs lib.c -> terminates; lib.c and lib.d listed once
def test_resolve_failed_dep_places_nothing_of_that_pick(): ...
    # p1 needs ok.dep and bad.dep (unresolvable) -> neither p1 nor ok.dep placed
```
- [ ] **Step 2: Run and see them fail.** Run `$PY -m pytest tests/test_hub_resolve.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `resolve_tier`** in `tools/hublib/resolve.py`, following the rules above.
- [ ] **Step 4: Run and see them pass.** Run `$PY -m pytest tests/test_hub_resolve.py -q`. Expected: all pass.
- [ ] **Step 5: Commit.** `git commit -m "hub: pick and dependency resolution with id guard"`

### Task 5: Index files

**Files:**
- Create: `tools/hublib/index.py`, `tests/test_hub_index.py`

**Interfaces:**
- Consumes: `AddonEntry`, `parse_index` (Task 3)
- Produces:
  - `class InvalidIndex(Exception)`
  - `render_index(entries: Iterable[AddonEntry]) -> bytes`:
    - `<?xml version="1.0" encoding="UTF-8"?>\n<addons>\n`, then each element serialized as UTF-8 in id order, each followed by `\n`, then `</addons>\n`;
    - for an entry with `path`, a `<path>` child is inserted as the first child of its `xbmc.addon.metadata`/`kodi.addon.metadata` extension (an empty one is created if absent);
    - the input elements are never mutated.
  - `validate_index(data: bytes) -> None`: raises `InvalidIndex` unless the data parses, the root is `addons`, and every `addon` has non-empty `id` and `version`.
  - `md5_hex(data: bytes) -> str`
  - `write_index(hub_root: str, dir_name: str, data: bytes) -> bool`: writes `addons.xml` and `addons.xml.md5` only when the bytes differ, and returns whether it wrote.
  - `read_index(hub_root: str, dir_name: str) -> Optional[Dict[str, AddonEntry]]`: None if the file is missing.

- [ ] **Step 1: Write the failing tests:**
```python
def test_render_index_sorted_and_path_inserted():
    # entries z.addon, a.addon(path="a.addon-1.0.zip") -> a.addon first; its metadata ext's first child is <path>a.addon-1.0.zip</path>
def test_render_index_greek_and_bom_stable():
    e = parse_index(b"\xef\xbb\xbf" + index_xml(addon_xml("plugin.video.alivegr", "3.0.0~beta8", summary="Ελληνική τηλεόραση")))
    out1 = render_index(e.values()); out2 = render_index(parse_index(out1).values())
    assert out1 == out2 and "Ελληνική τηλεόραση".encode("utf-8") in out1
def test_validate_index_rejects():
    for bad in [b"<html/>", b"<addons><addon version='1'/></addons>", b"not xml"]:
        with pytest.raises(InvalidIndex): validate_index(bad)
def test_write_index_only_on_change(tmp_path):
    assert write_index(str(tmp_path), "d", b"<addons/>\n") is True
    assert (tmp_path / "d" / "addons.xml.md5").read_text() == hashlib.md5(b"<addons/>\n").hexdigest()
    assert write_index(str(tmp_path), "d", b"<addons/>\n") is False
def test_read_index_missing_is_none(tmp_path):
    assert read_index(str(tmp_path), "nope") is None
```
- [ ] **Step 2: Run and see them fail.** Run `$PY -m pytest tests/test_hub_index.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `tools/hublib/index.py`.** Deep-copy elements before inserting `<path>`. Serialize with `ET.tostring(el, encoding="unicode")` and encode as UTF-8.
- [ ] **Step 4: Run and see them pass.** Run `$PY -m pytest tests/test_hub_index.py -q`. Expected: all pass.
- [ ] **Step 5: Commit.** `git commit -m "hub: canonical index files"`

### Task 6: Repository addon rendering

**Files:**
- Create: `tools/hublib/repoaddon.py`, `tests/test_hub_repoaddon.py`, `tests/fixtures/hub/repository_addon_1.5.xml` (verbatim copy of `git show wizard-v2:repo/repository.vagval/addon.xml`)

**Interfaces:**
- Consumes: `HubDir` (Task 2)
- Produces:
  - `PUBLIC_BASE = "https://vagval.com/repo.vagval/"`
  - `render_repository_addon(current: bytes, dirs: List[HubDir], hub_base_url: str, version: str, local_base: Optional[str] = None) -> bytes`. It:
    - keeps every `<dir>` whose `<info>` does not start with `hub_base_url`, in order, and removes those that do;
    - appends one `<dir>` per hub dir, with `minversion` (and `maxversion` when not None), `<info>{hub_base_url}{name}/addons.xml`, `<checksum>{…}/addons.xml.md5` and `<datadir>{datadir}`;
    - sets the addon `version`, `name="VagVal Hub"`, the repository extension `name="VagVal Hub"`, and the metadata `<summary>VagVal Hub</summary>`;
    - when `local_base` is given, replaces the `PUBLIC_BASE` prefix with `local_base` in every info/checksum/datadir text that starts with it;
    - outputs an XML declaration with 4-space indentation.

- [ ] **Step 1: Write the failing tests:**
```python
def test_render_keeps_own_dirs_and_appends_hub_dirs(): ...
    # from the 1.5 fixture + 2 HubDirs: first three <dir> infos are the fixture's repo/leia/matrix URLs unchanged;
    # 4th has minversion="20.90.0" maxversion="21.89.99", info ".../hub/umbrella-omega-omega/addons.xml", no <hashes>
def test_render_replaces_previous_hub_dirs(): ...
    # render twice with different dir lists -> only the second list's hub dirs present
def test_render_sets_name_and_version(): ...
    # root.get("version") == "1.5"; root.get("name") == "VagVal Hub"; repository extension name == "VagVal Hub"; id unchanged
def test_render_local_base_rewrites_only_our_urls(): ...
    # local_base="http://192.168.1.10:8000/" -> own and hub info/checksum start with it; hub datadir (upstream) unchanged
```
- [ ] **Step 2: Run and see them fail.** Run `$PY -m pytest tests/test_hub_repoaddon.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `tools/hublib/repoaddon.py`.** Use `ET.indent` where it exists (3.9+); on 3.8, use a small recursive indent helper.
- [ ] **Step 4: Run and see them pass.** Run `$PY -m pytest tests/test_hub_repoaddon.py -q`. Expected: all pass.
- [ ] **Step 5: Commit.** `git commit -m "hub: render repository.vagval with hub dirs"`

### Task 7: `make_hub.py update` (the run)

**Files:**
- Create: `tools/make_hub.py`, `tests/test_hub_update.py`

**Interfaces:**
- Consumes: Tasks 1–6
- Produces:
  - `@dataclass UpdateReport(changes: List[str], problems: List[str], failed_sources: List[str], unreleased: List[str], changed_dirs: List[str])`
  - `own_ids(repo_root: str) -> Set[str]`: ids in `repo/zips/addons.xml` and `matrix/zips/addons.xml`
  - `released_dirs(addon_xml: bytes, hub_base_url: str) -> Set[str]`: hub dir names in the repository addon
  - `run_update(config: Config, hub_root: str, repo_root: str, net) -> UpdateReport`
  - `render_summary(report: UpdateReport) -> str`: markdown with the sections "Updated", "Problems", "Failing sources", "Not released yet"
  - `commit_message(report: UpdateReport) -> str`. First line `hub: <n> change(s)`, or `hub: <id> <old> → <new>` when there is exactly one change; then one line per change.
  - `main(argv: Optional[List[str]] = None) -> int` with subcommand `update --sources hub/sources.json --hub hub --repo-root . [--summary PATH] [--message PATH]`

`run_update` steps (spec §6.6):
1. Fetch every tier's official index with `net.fetch` and parse it. **If any official index fails, raise `SystemExit(2)` before writing anything.**
2. Read the last good index for every hub dir with `read_index`.
3. Build each source's feeds:
   - **feed:** `parse_index(net.fetch(info))` per source dir.
   - **folder:** `newest_zip(net.list_folder(...))`. If the filename equals the last good entry's `path`, reuse that entry. Otherwise fetch the zip from `datadir + filename`, `parse_addon_xml(addon_xml_from_zip(...), path=filename)`, and assert that the id equals the pick.
   - **Any `FeedError` marks the whole source failed.** Its feeds become its last good entries, it is added to `failed_sources`, and none of its dirs are written this run.
4. Run `resolve_tier` per tier.
5. **Zip check.** For each placed entry, compute its zip URL: `datadir.rstrip("/") + "/" + (path or f"{id}/{id}-{version}.zip")`. Deduplicate the URLs across tiers.
   - If `net.url_ok` is False and the last good index has an older entry for that id whose zip is ok, keep the old entry and note `"{id} {new}: zip missing, kept {old}"`.
   - Otherwise drop the entry and note `"{id}: zip missing, dropped"`.
6. Render each non-failed dir's index and run `validate_index` on it. If validation fails, keep the old file and add the dir's source to `failed_sources`. Otherwise `write_index`. Record each `"{id} {old} → {new}"` (or `"{id} new"` / `"{id} removed"`), deduplicated across tiers.
7. `unreleased` lists the hub dirs not in `released_dirs(repo/repository.vagval/addon.xml)`.

- [ ] **Step 1: Write the failing tests** (all with `FakeNet` and a tmp repo root holding a minimal `repo/zips/addons.xml`, `matrix/zips/addons.xml` and `repo/repository.vagval/addon.xml`):
```python
def test_update_writes_indexes_and_reports_change(tmp_path): ...
    # first run: hub/umbrella-omega-omega/addons.xml exists, contains plugin.video.umbrella 6.8.04; report.changes == ["plugin.video.umbrella new"]
def test_update_second_run_no_change(tmp_path): ...
    # same FakeNet -> report.changed_dirs == [] and files' mtimes unchanged
def test_failed_source_keeps_last_good(tmp_path): ...
    # run 1 ok; run 2 the feed URL serves "<html>404</html>" -> files byte-identical, "umbrella" in report.failed_sources
def test_official_index_failure_writes_nothing(tmp_path): ...
    # official URL missing from FakeNet -> SystemExit(2), hub/ not created
def test_missing_zip_keeps_previous_version(tmp_path): ...
    # run 1 with 6.8.03 ok; run 2 feed has 6.8.04 but its zip not ok -> index still 6.8.03, problem mentions "kept 6.8.03"
def test_folder_source_reuses_entry_when_unchanged(tmp_path): ...
    # run 2 with same folder listing -> the zip URL is not in net.fetched
def test_folder_source_writes_path(tmp_path): ...
    # index entry for plugin.video.fen has <path>plugin.video.fen-4.0.50.zip</path>
def test_unreleased_dirs_reported(tmp_path): ...
    # repository addon without hub dirs -> every hub dir name appears in report.unreleased
def test_commit_message_single_and_many(): ...
    # one change -> "hub: plugin.video.prism 5.0.76 → 5.0.77"; three -> first line "hub: 3 changes"
def test_update_never_writes_outside_hub(tmp_path): ...
    # snapshot every file outside hub/ before and after -> identical
```
- [ ] **Step 2: Run and see them fail.** Run `$PY -m pytest tests/test_hub_update.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `tools/make_hub.py`.** `main` builds `Net()` for real runs. `--summary` and `--message` write `render_summary(report)` and `commit_message(report)` when given. The exit code is 0 even with problems or failed sources: they are reported, not fatal. Only a config error or an official-index failure exits non-zero.
- [ ] **Step 4: Run all hub tests.** Run `$PY -m pytest tests/test_hub_*.py -q`. Expected: all pass.
- [ ] **Step 5: Commit.** `git commit -m "hub: update run with last-good, zip checks, summary"`

### Task 8: `make_hub.py release`, the real sources, first indexes

**Files:**
- Modify: `tools/make_hub.py` (add `release`), `tests/test_hub_update.py` (release tests), `repo/repository.vagval/addon.xml`
- Create: `hub/sources.json`, `hub/<dir>/addons.xml(.md5)` (generated), `.gitignore` entry for `__pycache__/` if absent

**Interfaces:**
- Consumes: `render_repository_addon` (Task 6), `load_config`/`hub_dirs` (Task 2)
- Produces: `release --sources hub/sources.json --addon repo/repository.vagval/addon.xml --version VERSION [--base-url URL] [--output PATH]`. Without `--output` it rewrites `--addon` in place. `--base-url` is passed through as `local_base`.

- [ ] **Step 1: Write the failing tests:**
```python
def test_release_rewrites_addon_in_place(tmp_path): ...
    # after main(["release", ...,"--version","1.5"]) the addon file has version 1.5 and one hub <dir> per hub_dirs(config)
def test_release_output_and_base_url(tmp_path): ...
    # --output other.xml --base-url http://10.0.0.2:8000/ -> original file untouched; output's hub info URLs start with http://10.0.0.2:8000/hub/
```
- [ ] **Step 2: Run, see them fail. Then implement `release`, and run them to see them pass.** Run `$PY -m pytest tests/test_hub_update.py -q`.
- [ ] **Step 3: Write `hub/sources.json`** with the starting list from spec §6.3:

  | Source | Kind and dirs | Pick / exclude |
  |---|---|---|
  | `umbrella` | dirs `nexus`, `omega` | pick `plugin.video.umbrella`; exclude `plugin.video.youtube` |
  | `kodifitzwell` | dir `main`: info `https://kodifitzwell.github.io/repo/packages/addons.xml`, datadir `https://kodifitzwell.github.io/repo/` | pick `plugin.video.pov` |
  | `coco` | dir `main`: `https://raw.githubusercontent.com/not-coco-joe/repository.cocoscrapers/master/zips/` | pick `script.module.cocoscrapers` |
  | `prism` | dir `main`: `https://raw.githubusercontent.com/Goldenfreddy0703/repository.prism/master/repo/zips/` | pick `plugin.video.prism` |
  | `jurialmunkey` | dirs `repo`, `omega`, `piers` | pick `plugin.video.themoviedb.helper` |
  | `a4ksubs` | dir `main`: info `https://raw.githubusercontent.com/newt-sc/a4kSubtitles/master/packages/addons.xml`, datadir `https://github.com/newt-sc/a4kSubtitles/archive` | pick `service.subtitles.a4ksubtitles` |
  | `jacktook` | dir `main`: `https://raw.githubusercontent.com/Sam-Max/repository.jacktook/master/repo/zips/` | pick `plugin.video.jacktook` |
  | `otaku` | dir `main`: `https://raw.githubusercontent.com/Goldenfreddy0703/repository.otaku/master/repo/zips/` | pick `plugin.video.otaku` |
  | `twilight0` | dirs `main` (`…/Twilight0/repository.twilight0/master/repo_dir/addons.xml.gz`, datadir `…/repo_dir/`) and `libs` (same under `repository.twilight0.libs`) | the 10 picks in spec §6.3 |
  | `smrzips` | dir `main`: info `https://raw.githubusercontent.com/Gujal00/smrzips/master/addons.xml`, datadir `…/smrzips/master/zips/` | no picks |
  | `bugatsinho` | dir `main`: info `https://raw.githubusercontent.com/bugatsinho/bugatsinho.github.io/master/addons.xml`, datadir `…/master/_zips` | picks `service.subtitles.greeksubs`, `plugin.video.cartoonsgr` |
  | `peno64` | dirs `repo` (`…/peno64/repository.peno64/master/repo/zips/`) and `matrix` (`…/matrix/zips/`) | pick `service.subtitles.opensubtitles-com-dualsub` |
  | `seriesly` | dir `main`: info `https://hermesgr.github.io/SerieslyGR/repo/addons.xml`, datadir `https://hermesgr.github.io/SerieslyGR/repo/zips/` | pick `plugin.video.seriesly` |
  | `tikipeter` | folder: `Tikipeter/Tikipeter.github.io`, folder `packages`, datadir `https://tikipeter.github.io/packages/` | pick `plugin.video.fen` |

  Where the table gives only a folder URL, `info` = that URL + `addons.xml` and `datadir` = that URL.

  `owners`: `{"script.module.resolveurl": "smrzips"}`.

  **Verify every source's dirs against its own repository addon.xml.** Copy the URLs and `minversion`/`maxversion` exactly. Read each one with `curl` or `gh api`. If it is only inside a repository zip, download the zip into a fresh directory under `/private/tmp/claude-501/s/441692777493/scratchpad/hub-repos/<source>/` and run `unzip -p` on just its `addon.xml`. Never extract or run anything else. Each source's repository zip URL is in `../ADDON-RESEARCH-2026-12-19.md`.
- [ ] **Step 4: Live dry run.** Run `$PY tools/make_hub.py update --sources hub/sources.json --hub hub --repo-root . --summary /private/tmp/claude-501/s/441692777493/scratchpad/hub-summary.md`. Expected: exit 0, and a summary with **no** "Failing sources".
  Read every "Problems" line. Each must be explained in the summary of this task (an expected drop such as an official-too-old dependency), or fixed in `sources.json`.
  Check that `hub/umbrella-omega-omega/addons.xml` contains `plugin.video.umbrella`, and that no index anywhere contains `plugin.video.youtube`, `script.module.requests` or `script.module.six`. Use `grep -L` / `grep -l`.
- [ ] **Step 5: Release 1.5 locally.**
  1. Copy `git show wizard-v2:repo/repository.vagval/addon.xml` over `repo/repository.vagval/addon.xml`.
  2. Run `$PY tools/make_hub.py release --sources hub/sources.json --addon repo/repository.vagval/addon.xml --version 1.5`.
  3. Run `$PY _repo_generator.py`.

  Expected: `repo/zips/repository.vagval/repository.vagval-1.5.zip` exists, the root `repository.vagval.zip` is 1.5, and `git status` shows changes only under `repo/`, `hub/`, `tools/`, `tests/` and the root zip. If `leia/` or `matrix/` changed, stop and report.
- [ ] **Step 6: Re-run `update`.** Expected: "Not released yet" is empty.
- [ ] **Step 7: Commit.**
```bash
git add hub repo repository.vagval.zip tools tests .gitignore
git commit -m "hub: starting sources, first indexes, repository.vagval 1.5 (VagVal Hub)"
```

### Task 9: Workflow and README

**Files:**
- Create: `.github/workflows/hub.yml`
- Modify: `README.md`

**Interfaces:**
- Consumes: the `make_hub.py update` CLI (Task 7)

`hub.yml`:
- **Triggers:** `push` (paths `tools/**`, `tests/**`, `hub/sources.json`, `.github/workflows/hub.yml`), `pull_request`, `schedule: [{cron: "17 * * * *"}]`, `workflow_dispatch`.
- **Job `tests`:** matrix of `{os: ubuntu-22.04, py: "3.8"}` and `{os: ubuntu-latest, py: "3.13"}`. Steps: `actions/checkout@v4`, `actions/setup-python@v5`, `pip install pytest`, `python -m pytest tests/test_hub_*.py -q`.
- **Job `update`:**
  - Condition: `if: github.ref == 'refs/heads/main' && vars.HUB_ENABLED == 'true' && github.event_name != 'pull_request'`. The schedule does nothing until the owner sets the repository variable `HUB_ENABLED=true`.
  - `needs: tests`, `permissions: {contents: write}`, `concurrency: {group: hub-update, cancel-in-progress: false}`.
  - Steps: checkout, python 3.13. Then run `python tools/make_hub.py update --sources hub/sources.json --hub hub --repo-root . --summary "$GITHUB_STEP_SUMMARY" --message "$RUNNER_TEMP/msg.txt"` with `env: {GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}}`.
  - Then, only if `git status --porcelain hub` is non-empty: `git add hub` (**only `hub`**), commit with `-F "$RUNNER_TEMP/msg.txt"` as `github-actions[bot]`, and `git push`.

README section "VagVal Hub":
- the install URL `https://vagval.com/repo.vagval/` and the four install steps;
- adding an addon from a linked developer: add its id to that source's `pick`; the workflow picks it up within the hour;
- linking a new developer: add a source, run `release --version <next>` and `_repo_generator.py`, review, commit;
- the `HUB_ENABLED` switch.

- [ ] **Step 1: Write `hub.yml` and the README section.**
- [ ] **Step 2: Validate the YAML.** Run `ruby -ryaml -e 'YAML.load_file(".github/workflows/hub.yml"); puts "ok"'` (macOS system Ruby). Expected: `ok`. Then grep the file: `grep -n "git add hub" .github/workflows/hub.yml` shows exactly one match, and `grep -c "_repo_generator" .github/workflows/hub.yml` prints `0`.
- [ ] **Step 3: Commit.** `git commit -m "hub: hourly workflow (off until HUB_ENABLED) and README"`

### Task 10: Local acceptance with the owner (no push)

**Files:** none committed. The local-test addon goes to the scratchpad.

- [ ] **Step 1: Build the local variant.**
  1. Find the Mac's LAN IP (`ipconfig getifaddr en0`).
  2. Run `$PY tools/make_hub.py release --sources hub/sources.json --addon repo/repository.vagval/addon.xml --version 1.5 --base-url http://<ip>:8000/ --output /private/tmp/claude-501/s/441692777493/scratchpad/hublocal/repository.vagval/addon.xml`.
  3. Copy `icon.png` and `fanart.png` next to it, and zip the `repository.vagval/` folder as `hublocal/repository.vagval-local.zip`.
  4. Copy that zip into the worktree root as `repository.vagval-local.zip`. It is untracked: don't commit it, and delete it after the test.
- [ ] **Step 2: Serve the worktree.** Run `python3 -m http.server 8000` from the worktree root, in the background.
- [ ] **Step 3: Owner checklist, done by the owner on their Kodi 21:**
  1. Add source `http://<ip>:8000/`, then **Install from zip file → repository.vagval-local.zip**. The repository shows as "VagVal Hub".
  2. **Install from repository → VagVal Hub:** Video add-ons lists Umbrella, POV, Prism, Fen, AliveGR, the Greek channels, Jacktook and Otaku. Program add-ons lists the wizard.
  3. Install Umbrella and then CocoScrapers. Install AliveGR (its dependencies arrive). Install Fen.
  4. Check that the wizard and Seren still show as up to date from the same repository.
  5. **Break one developer.** Edit the served `hub/prism-main-omega/addons.xml` so Prism's version is one higher (the zip doesn't exist), and refresh with **Check for updates**. Prism's update fails. Everything else refreshes, and the wizard and Seren still update.
- [ ] **Step 4: Undo.** Restore the edited index with `git checkout hub/`, stop the server, and delete `repository.vagval-local.zip`. The owner reinstalls the public `repository.vagval.zip` later, after release.
- [ ] **Step 5: Report to the owner** what passed. **Push, merging to `main`, and `HUB_ENABLED=true` happen only after the owner's explicit yes, each as its own step.**
