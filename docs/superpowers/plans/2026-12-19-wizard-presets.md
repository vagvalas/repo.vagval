# VagVal Wizard Presets Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn wizard v2 (`plugin.program.vagval`, never released) into wizard 2.0.0, which installs owner-made *presets* part by part (addons by category, skin, language, Greek subtitles and their look, Kodi settings, addon settings layouts) through Kodi's own repositories, with On top / Smart reset / FULL reset, a DNS check with per-platform help, and the owner's tools to make and check presets.

**Architecture:** Keep v2's tested core (fs, env, backup/restore, keepmap, rules, overlay, record, firstrun, maintenance, space, versions) and delete its build model. A new pure-Python core (`presets`, `remote`, `reset`, `presetrun`, `dns`) holds every rule and is tested on a desktop. The Kodi layer (`env`, `ui`, `router`) adapts it: Phase A (backup, logins, removal, marker) runs in the plugin; Phase B (installs through `InstallAddon`, settings through JSON-RPC and `xbmcaddon`) runs at once for On top, or from the service on the next start after a reset, resumable from a marker. Owner tools in `tools/` reuse the core and the Hub's `tools/hublib`.

**Tech Stack:** Python 3.8-compatible stdlib only (plus Kodi's `script.module.certifi` at runtime), Kodi 20/21/22 Python API (`xbmc`, `xbmcaddon`, `xbmcgui`, `xbmcplugin`, `xbmcvfs`), pytest with the fake Kodi modules in `tests/fakes`, GitHub Actions.

**Spec:** docs/superpowers/specs/2026-12-19-wizard-presets-design.md

## Global Constraints

- Worktree: `/Users/vaggosval/claude_projects/kodi-repo/repo.vagval-presets`, branch `wizard-presets`. Every command runs from the worktree root.
- Test runner: `PY=/private/tmp/claude-501/s/441692777493/scratchpad/hubvenv/bin/python` (Python 3.13 with pytest 9.2; install nothing else); run tests as `"$PY" -m pytest <paths> -q`. The v2 suite (1,372 tests) passes in this venv today; nothing is missing.
- Python 3.8 (Kodi 20/21 on Windows); no modules removed in 3.12+ (no `imp`, `distutils`, `cgi`, `telnetlib`, `asynchat`, …); Kodi 22 (Python 3.14) should work. Write `# type:` comments or `typing` generics that parse on 3.8 (no `list[str]`, no `X | Y`).
- Dependencies: stdlib plus `script.module.certifi` only (v2). Nothing third-party in the wizard or the tools.
- All Kodi file access goes through `xbmcvfs` (KodiFS) — tvOS. `vagval/core/*` never imports `xbmc*` (`tests/test_core_isolation.py` enforces it).
- Addon id `plugin.program.vagval`, version **2.0.0** (`vagval.VERSION`), requires `xbmc.python` **3.0.1** and `script.module.certifi` **2023.5.7**.
- Kodi tiers: Kodi 20 (Nexus) and 21 (Omega) supported, Kodi 22 (Piers) should work. Preset Kodi ranges are internal `xbmc.addon` versions from `versions.kodi_range_for_major` (20 → `20.0.0`–`20.89.99`, 21 → `21.0.0`–`21.89.99`, 22 → `21.90.0`–`22.89.99`).
- Pages URLs (`vagval/__init__.py`): `PRESETS_URL = "https://vagval.com/repo.vagval/presets/presets.json"`, `CATEGORIES_URL = "https://vagval.com/repo.vagval/presets/categories.json"`, `DNS_HELP_URL = "https://vagval.com/repo.vagval/wizard/dns-help.json"`, `KEEPMAP_URL = "https://vagval.com/repo.vagval/builds/keepmap.json"`. Fetched over TLS only (`download.fetch_bytes`, certifi fallback), last good copy cached, bundled copy as the last fallback.
- Device and remote-access denylist: `rules.DEVICE_SETTING_PATTERNS` and `rules.PRIVATE_SETTING_PATTERNS` (`rules.is_excluded_setting`). No preset ever carries or applies a setting they match; FULL reset keeps exactly the `DEVICE_SETTING_PATTERNS` ones.
- Presets never carry logins: no keepmap-listed setting and no setting whose id matches `token|secret|passw|apikey|api_key|auth|refresh|cookie|session` with a value that is not empty, `true`, `false` or a number.
- UI strings live only in `resources/language/resource.language.en_gb/strings.po` and `resource.language.el_gr/strings.po` (English + Greek, same ids, same `{fields}`).
- Every commit message ends with a blank line and `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` (use a second `-m`).
- Nothing is pushed, merged into `main`, released or published by any task. The owner tests on their own Kodi (Task 18) and says yes before any push.

## Review Focus

1. Addon ids that differ only in case (`plugin.video.AliveGR` vs `plugin.video.alivegr`) on case-insensitive Windows/macOS folders: `replaces` must find and remove the old folder whatever its case, and keep sets compare lower-cased — test `test_replaces_remove_the_old_folder_case_insensitively_before_installing` in Task 9 (plus `test_smart_keep_compares_ids_case_insensitively` in Task 6).
2. A captive portal or proxy answering 200 with an HTML page instead of `presets.json`/`dns-help.json`/`keepmap.json`: the wizard must use the cached or bundled copy and never crash or cache the HTML — test `test_captive_portal_html_falls_back_to_cache_and_keeps_it` in Task 4.
3. Greek text and builtin-special characters (quotes, commas, parentheses) in preset names, login hints and skin string settings: JSON round-trips unescaped and `Skin.SetString` quotes them correctly — tests `test_round_trip_keeps_greek_text_and_types` in Task 3 and `test_set_skin_setting_builtins` in Task 8.
4. A Kodi setting whose stored text must become another JSON-RPC type (bool, int, list) or that the running Kodi version does not have (Kodi 22 renames): coerce by the current value's type, refuse cleanly, never send a wrong-typed value — tests `test_set_kodi_setting_coerces_to_the_current_type` and `test_set_kodi_setting_unknown_to_this_kodi_is_false` in Task 8.
5. The DNS leak-test service down, blocked, or answering something unexpected (no id, HTML, zero DNS rows): show "couldn't check" plus the platform help, never "OK" — tests `test_classify_unknown_without_resolvers` and `test_probe_refuses_an_id_that_is_not_one` in Task 10, `test_dns_check_when_bash_ws_is_down_still_shows_help` in Task 13.

---

## File Structure

`LIB` below is `matrix/plugin.program.vagval/resources/lib/vagval`; `ADDON` is `matrix/plugin.program.vagval`. Task file lists spell paths out in full.

| Path | Change | Responsibility |
|---|---|---|
| `LIB/__init__.py` | modify | constants: `ADDON_ID`, `VERSION`, `USER_AGENT`, the four Pages URLs (build URLs removed) |
| `LIB/core/presets.py` | create | preset catalog model, parsing/validation, Kodi range, part keys, selection, install order, checklist rows, update lookup |
| `LIB/core/remote.py` | create | fetch → cache → bundled fallback for small JSON documents |
| `LIB/core/reset.py` | create | everything that removes things from a Kodi home: v2's wipe (moved from `apply.py`), installed-addon scan, dependency closure, smart keep set, smart/FULL removal, `ApplyReport` |
| `LIB/core/presetrun.py` | create | `PresetOps` contract, setting coercion, repository check, Phase B runner, live login restore, retry mapping |
| `LIB/core/dns.py` | create | DNS probe interface + bash.ws probe, resolver classification, platform → help text |
| `LIB/core/installer.py` | modify | Phase A for presets (`start_preset`, `full_reset`); backups and restores kept; build install deleted |
| `LIB/core/apply.py` | modify | `apply_restore` only (restore a staged backup) |
| `LIB/core/record.py` | modify | `PresetMarker`, `InstallRecord.parts/failed_parts`, `WizardPaths.preset_marker/cache`, `PRESET_LOGINS` |
| `LIB/core/firstrun.py` | modify | interrupted-reset detection knows the preset marker; restore first start kept |
| `LIB/core/keepmap.py` | modify | `without_logins`, `credential_problems`, `merge_settings_xml` |
| `LIB/core/overlay.py`, `LIB/core/rules.py` | modify | `device_settings_only`, `is_device_setting`; build-only rules removed |
| `LIB/core/manifest.py`, `package.py`, `validate.py`, `staging.py`, `space.py`, `download.py` | modify | backup kind only; small fetches only |
| `LIB/core/catalog.py` | delete | build catalog |
| `LIB/kodi/env.py` | modify | `KodiPlatformOps(PresetOps)`; `lookup_host`, `read_os_release`, `ui_language` |
| `LIB/kodi/ui.py` | modify | string ids `S`, document loaders, setup progress UIs, result dialog |
| `LIB/kodi/router.py` | modify | screens and actions (Home, Presets, checklist, mode, FULL reset, DNS, retry, service) |
| `ADDON/addon.xml`, `ADDON/resources/settings.xml` | modify | 2.0.0 texts; hidden `presets_url` setting |
| `ADDON/resources/language/resource.language.en_gb/strings.po` | modify | English strings |
| `ADDON/resources/language/resource.language.el_gr/strings.po` | create | Greek strings |
| `ADDON/resources/presets.json`, `ADDON/resources/dns-help.json` | create | bundled fallbacks (refreshed at release) |
| `presets/presets.json`, `presets/categories.json`, `wizard/dns-help.json` | create | published on Pages |
| `builds/keepmap.json` + `ADDON/resources/keepmap.json` | keep (maybe add Umbrella) | login map, identical copies |
| `builds/builds.json`, `tools/make_build.py`, `tools/check_build.py` | delete | build model |
| `tools/presetlib/__init__.py`, `tools/presetlib/indexes.py` | create | which ids each Kodi tier can install (Hub dirs, our tiers, official index, Kodi built-ins) |
| `tools/make_preset.py`, `tools/check_presets.py` | create | owner's preset maker; CI check |
| `.github/workflows/wizard-ci.yml` | modify | `builds` job → `presets` job |
| `tests/helpers.py` | modify | `FakeUI`, `Clock`, `manifest_bytes`, `good_backup_members`, `preset_dict`, `make_reset_home`, `FakePresetOps` |
| `tests/fakes/*.py` | modify | per-addon settings, `Settings.Get/SetSettingValue`, `getLanguage`, `multiselect`, `select`, `DialogProgressBG` |
| `tests/test_*.py`, `tests/kodi/test_*.py` | create/modify | per task |
| `README.md` | modify | merge, then presets docs |

---

### Task 1: Merge `origin/main` (VagVal Hub, wizard 1.6.1) into `wizard-presets`

**Files:**
- Modify (conflict resolution): `.gitignore`, `README.md`, `matrix/plugin.program.vagval/addon.xml`, `matrix/plugin.program.vagval/default.py`, `matrix/zips/addons.xml`, `matrix/zips/addons.xml.md5`, `matrix/zips/plugin.program.vagval/addon.xml`, `repo/repository.vagval/addon.xml`, `repo/zips/addons.xml`, `repo/zips/addons.xml.md5`, `repo/zips/repository.vagval/addon.xml`, `repo/zips/repository.vagval/repository.vagval-1.5.zip`, `repository.vagval.zip`
- Delete: `matrix/zips/plugin.program.vagval/plugin.program.vagval-2.0.0.zip` (v2's build-model zip; a stale zip of the same version would stop `_repo_generator.py` from writing the real one in Task 17)
- Take main's: `matrix/zips/plugin.program.vagval/icon.png`
- Test: existing suites (wizard `tests/test_*.py`, `tests/kodi/`, hub `tests/test_hub_*.py`)

**Interfaces:**
- Consumes: `origin/main` at `9640bc4` or later (already fetched; local `main` is stale — never use it).
- Produces: a merge commit whose tree has main's `hub/**`, `tools/make_hub.py`, `tools/hublib/**`, `tests/hub_fakes.py`, `tests/test_hub_*.py`, `tests/fixtures/hub/**`, `.github/workflows/hub.yml`, `repo/repository.vagval/*` (1.5, the Hub), root `repository.vagval.zip`, `repo/zips/**`, `matrix/zips/**` (wizard 1.6.1 listed), main's `docs/superpowers/{specs,plans}/2026-12-19-vagval-hub*`, plus the branch's v2 wizard source `matrix/plugin.program.vagval/**`. Later tasks import `hublib` from `tools/` and read `hub/sources.json` and `hub/<dir>/addons.xml`.

- [ ] **Step 1: Check the starting point**

Run: `git status --short && git log -1 --format=%h origin/main && git merge-tree --write-tree --name-only HEAD origin/main | sed -n '2,40p'`
Expected: clean tree; `9640bc4` (or newer); the conflicted files are exactly the 13 in **Files** above. If any other file conflicts, stop and report it instead of guessing.

- [ ] **Step 2: Start the merge**

Run: `git merge --no-ff --no-commit origin/main`
Expected: `Automatic merge failed; fix conflicts and then commit the result.` with those 13 conflicts.

- [ ] **Step 3: Take main's repository addon, root zip and every generated `*/zips/*` file**

```bash
git checkout --theirs -- repo/repository.vagval/addon.xml repo/zips/addons.xml repo/zips/addons.xml.md5 \
  repo/zips/repository.vagval/addon.xml repo/zips/repository.vagval/repository.vagval-1.5.zip repository.vagval.zip \
  matrix/zips/addons.xml matrix/zips/addons.xml.md5 matrix/zips/plugin.program.vagval/addon.xml
git checkout origin/main -- matrix/zips/plugin.program.vagval/icon.png
git rm -q matrix/zips/plugin.program.vagval/plugin.program.vagval-2.0.0.zip
```
The generated `*/zips/addons.xml(.md5)` stay main's (they list wizard 1.6.1, which is live). Do **not** run `_repo_generator.py` now; it runs once, in Task 17's local release step.

- [ ] **Step 4: Keep the branch's wizard source**

Run: `git checkout --ours -- matrix/plugin.program.vagval/addon.xml matrix/plugin.program.vagval/default.py`
Expected: `matrix/plugin.program.vagval/addon.xml` says `version="2.0.0"`; `default.py` is v2's 10-line entry point calling `router.route(sys.argv)`.

- [ ] **Step 5: Resolve `.gitignore` (add/add) as the union of both**

Write `.gitignore` as exactly:
```
.venv/
__pycache__/
*.pyc
.pytest_cache/
dist/
```

- [ ] **Step 6: Resolve `README.md`**

Keep the branch's README as the base. After its last section append main's `## VagVal Hub` section verbatim (from the `## VagVal Hub` heading to the end of main's file: `git show origin/main:README.md`), except drop main's `### Merging \`wizard-v2\` later` subsection — this merge carries it out. Drop main's own two-line `## RELEASES = BUILDS` paragraph (the branch has the longer one; Task 2 replaces it). No conflict markers remain.

- [ ] **Step 7: Verify nothing is left unresolved**

Run: `git diff --name-only --diff-filter=U; grep -n '^<<<<<<<\|^>>>>>>>\|^=======$' README.md .gitignore matrix/plugin.program.vagval/addon.xml`
Expected: no output.

- [ ] **Step 8: Run both suites**

Run: `"$PY" -m pytest -q -p no:cacheprovider`
Expected: all pass (the 1,372 wizard tests plus the hub tests).

- [ ] **Step 9: Prove the hub tests do not depend on the wizard's `tests/conftest.py`**

Run: `"$PY" -m pytest tests/test_hub_*.py -q -p no:cacheprovider --noconftest`
Expected: all pass. (`hub_fakes.py` sets up its own `sys.path`. `.github/workflows/wizard-ci.yml` runs `python -m pytest -q` — every test, hub included — on 3.8 and 3.13; `hub.yml` keeps running `tests/test_hub_*.py`. No workflow change is needed here.)

- [ ] **Step 10: Commit the merge**

```bash
git add -A
git commit -m "merge origin/main (VagVal Hub, wizard 1.6.1) into wizard-presets" -m "Keeps main's repository.vagval 1.5, hub, root zip and generated zips; keeps the branch's v2 wizard source. Generated addons.xml files are regenerated only at release." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Remove the build model (spec §6.1)

**Files:**
- Delete: `matrix/plugin.program.vagval/resources/lib/vagval/core/catalog.py`, `tools/make_build.py`, `tools/check_build.py`, `builds/builds.json`, `tests/test_catalog.py`, `tests/test_tools.py`
- Create: `matrix/plugin.program.vagval/resources/lib/vagval/core/reset.py`, `tests/test_build_model_gone.py`
- Modify: `LIB/__init__.py`, `LIB/core/{download,space,manifest,package,validate,staging,rules,apply,installer,firstrun}.py`, `LIB/kodi/{ui,router}.py`, `matrix/plugin.program.vagval/resources/settings.xml`, `.github/workflows/wizard-ci.yml`, `README.md`, `tests/helpers.py`
- Test (edit): `tests/test_{download,space,manifest,package,validate,staging,apply,installer,firstrun,keepmap}.py`, `tests/kodi/test_router.py`, `tests/kodi/test_env.py`

**Interfaces:**
- Consumes: v2 code as merged in Task 1.
- Produces:
  - `vagval.core.reset.ApplyReport` — `@dataclass ApplyReport(locked: List[str], db_written: bool = False, emptied: List[str] = field(default_factory=list), removed_addons: List[str] = field(default_factory=list))`; re-exported by `vagval.core.apply`.
  - `vagval.core.reset.wipe_home(fs: FS, home: str, locked: List[str], emptied: List[str]) -> None` — v2's `apply._wipe` moved unchanged, with its private helpers (`_protected`, `_clear`, `_clear_databases`, `_empty`, the `_KEPT_USERDATA_*`, `_ADDONS_DB_FILE`, `_DATABASE_FILE`, `_PROTECTED`, `_WIZARD` constants) and `BROKEN_SUFFIX = ".vagval-broken"`.
  - `vagval.core.apply.apply_restore(fs: FS, paths: WizardPaths, manifest: Manifest, now: str) -> ApplyReport` — v2's `apply_install(..., mode="restore", ...)`: check staged → `wipe_home` → copy staged → merge `manifest.settings` → mark addons in the Addons DB. It no longer writes the install record (the restore writes its own).
  - `vagval.core.manifest.KINDS == ("backup",)`.
  - `vagval.core.installer` keeps `InstallEnv`, `InstallOutcome`, `InstallUI` (methods `progress`, `cancelled`), `make_backup`, `restore_backup`, `_unfinished_install`, `_roll_back`, `_finish`, `_drop_saved_logins`, `NOW_FORMAT`, `KEEP_LOGINS`, `KEEP_FILES_JSON`, `RECORD_SUFFIX`.
  - `vagval.core.staging.stage(zip_path, fs, staging_dir, km, kodi_version, tmp_dir=None) -> Manifest`; `validate.validate_package(zip_path, km, tmp_dir=None)`.
  - `tests/helpers.py`: `FakeUI` and `Clock` (moved verbatim from `tests/test_installer.py`, minus `confirm_without_backup`/`allow_no_backup`), `manifest_bytes(**over)` (default `"kind": "backup"`, `"id": "backup"`), `good_backup_members(**over)` (replaces `good_build_members`: a backup zip `validate_package` accepts).
  - After this task `router._SCREENS` keys are `{"home", "backups", "maintenance", "about"}` and `router._ACTIONS` keys `{"backup_now", "restore", "maint", "noop"}` (Tasks 12–13 add to both).

- [ ] **Step 1: Write the failing tests**

`tests/test_build_model_gone.py`:
```python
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
```
In `tests/kodi/test_router.py` add:
```python
def test_router_has_no_build_screens():
    assert not {"builds", "build"} & set(router._SCREENS) and {"home", "backups", "maintenance", "about"} <= set(router._SCREENS)
    assert not {"install", "changelog", "savedata"} & set(router._ACTIONS)
```

- [ ] **Step 2: Run them to see them fail**

Run: `"$PY" -m pytest tests/test_build_model_gone.py "tests/kodi/test_router.py::test_router_has_no_build_screens" -q`
Expected: FAIL (catalog spec found, `KINDS == ("build", "backup")`, `install_build` present, no `vagval.core.reset`).

- [ ] **Step 3: Delete the build files**

`git rm` the six files under **Delete**.

- [ ] **Step 4: Cut the build kind out of the core**

Rule: delete everything that only the build kind, `install_build`, the catalog, build downloads or the keep-data toggles use; keep everything a backup or restore still exercises. Concretely:
- `LIB/__init__.py`: remove `CATALOG_URL`, `RELEASE_BASE` (Task 3 adds the preset URLs; keep `KEEPMAP_URL`).
- `download.py`: remove `download()` and every private helper only it uses (the backoff constants, `_download`, `_receive`, `_pause`, `_remove`, …). `make_opener`, `fetch_bytes`, `DownloadError`, `Opener` and the helpers they use stay.
- `space.py`: keep `check_space` (and `_MB`); remove `install_need`, `unpacked_size`, `unpack_need`, `catalog_min_free_mb`, `CATALOG_MARGIN_MB`, `_INSTALL_FACTOR`.
- `manifest.py`: `KINDS = ("backup",)`.
- `package.py`: remove the build branch of `build_package` (`scrub`, `allow_suspect` parameters, `_stage_settings_databases`, `_find_logins`, `_scrub_logins`, `find_suspects`, `_suspect_settings`, `_SUSPECT_SETTING_ID`, `_NOT_A_LOGIN_VALUE`, `_ADDON_SETTINGS`, `_ADDRESS_LOGIN`, `_DATABASE_SECTION`, `_BUILD_USERDATA_FOLDERS`, the `kind == "build"` paths of `_violation_check`/`_userdata_members`). `PackageReport.scrubbed/suspects` and `PackageError.credentials/suspect` go too.
- `validate.py`: drop the `expected` parameter, `_expected_problems`, `_enable_problems` and the `BuildEntry` import. `staging.py`: drop `expected` and the `BuildEntry` import.
- `rules.py`: drop `FORBIDDEN_PREFIXES`, `FORBIDDEN_FILES`, `ALLOWED_USERDATA`, `build_path_violation` if nothing else uses them (grep first; `backup_path_violation`, `is_safe_member`, `is_addon_database`, `is_binary_addon`, `addon_id`, `is_repository_addon`, `is_excluded_setting` and the setting patterns stay).
- `apply.py`: remove `MODES`, `KeepOptions`, `KEEP_FILES`, `_remove_dropped`, `_restore_keep_data`; keep `_staged_member_skipped`, `_copy_staged`, `_merge_settings`, `_mark_addons`, `_check_staged` (the restore uses them); replace `apply_install` with `apply_restore` (Interfaces). Move `_wipe` and its helpers to `reset.py` as `wipe_home`; `apply.py` imports `ApplyReport`, `BROKEN_SUFFIX`, `wipe_home` from `.reset`.
- `installer.py`: remove `install_build`, `_install`, `download_path`, `_stage`'s `expected`, `_read_keep_files`, `_write_pending_logins`, `STAGES`'s `"download"` (now `STAGES = ("check", "backup", "install")`), `INSTALL_MODES`, `DOWNLOAD_RETRIES`, and `InstallUI.confirm_without_backup`. `_restore` calls `apply_restore(fs, paths, manifest, env.now())`. Update the module docstring's reason list to the reasons that remain.
- `firstrun.py`: reword the English summary constants that say "build": `READY_TITLE = "{name} v{version} ready"`, `GAVE_UP = "Setup didn't finish after {n} tries \u2014 open the wizard and choose Maintenance \u2192 Finish setup"`, `NO_BACKUP = "The last change didn't finish and there's no backup to restore. Open the wizard to try again."`.

- [ ] **Step 5: Cut the build screens out of the Kodi layer**

- `ui.py`: remove `catalog_url`, `load_catalog`, `keep_options`, `kept_sentence`, `_flag`, the `"download:*"` and `"invalid_build"` sentences (`_DOWNLOAD_SENTENCES`, `_HTTP`), `ProgressUI.confirm_without_backup`, `_STAGE_TEXT["download"]`, and the `S` ids only those used.
- `router.py`: remove the `builds` and `build` screens, the `install`, `changelog`, `savedata` actions, `_find`, `_newest_of_each`, `_art`, `_update_for`, `_update_check` (and its call in `service_main`), and the Home lines for the current build, its update and Save data. Home lists Finish setup (when unfinished), Backup / Restore, Maintenance, About.
- `resources/settings.xml`: one category (`id="advanced"`, `label="30001"`) with one hidden group holding one setting, `presets_url` (type string, label 30006, level 4, `<default>https://vagval.com/repo.vagval/presets/presets.json</default>`, allowempty, `<visible>false</visible>`). The `keep_*` settings go.
- `.github/workflows/wizard-ci.yml`: delete the `builds` job (Task 15 adds `presets`).
- `README.md`: delete the branch's "RELEASES = BUILDS", "How to make a build" and catalog-check sections (Task 17 writes the presets docs).

- [ ] **Step 6: Update the tests**

Delete a test when it exercises only a build zip or manifest of kind `build`, `install_build`, downloads of build zips, the catalog, `make_build`/`check_build`, `KeepOptions`/keep files, apply modes `fresh`/`update`, the removed `space` helpers, the removed router screens/actions, or the daily build update check. Rewrite it to a backup zip (`good_backup_members`, `manifest_bytes(kind="backup")`) when it exercises a rule backups still meet (unsafe names, member sizes, Kodi range, staging clean-up, wipe behaviour, restore). Move `FakeUI` and `Clock` from `tests/test_installer.py` into `tests/helpers.py`. Keep the wipe tests in `tests/test_apply.py` driving `apply_restore`.

- [ ] **Step 7: Run everything**

Run: `"$PY" -m pytest -q -p no:cacheprovider && grep -rnE "BuildEntry|install_build|catalog_url|kind == \"build\"|make_build|check_build|builds\.json|KeepOptions|confirm_without_backup" matrix/plugin.program.vagval tools tests .github`
Expected: all tests PASS; grep prints nothing.

- [ ] **Step 8: Commit**

```bash
git add -A
git commit -m "wizard: remove the build model (catalog, build downloads, make/check_build, fresh/update installs); wipe moves to core/reset.py" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: The preset catalog (spec §6.2)

**Files:**
- Create: `matrix/plugin.program.vagval/resources/lib/vagval/core/presets.py`, `tests/test_presets.py`
- Modify: `matrix/plugin.program.vagval/resources/lib/vagval/__init__.py`, `tests/helpers.py`

**Interfaces:**
- Consumes: `versions.in_range`, `versions.parse_version`, `versions.compare_versions`, `rules.is_excluded_setting`.
- Produces (all in `vagval.core.presets`):
  - Constants: `SCHEMA = 1`, `PART_SKIN = "skin"`, `PART_LANGUAGE = "language"`, `PART_SUBTITLES = "subtitles"`, `PART_KODI = "kodi_settings"`, `ADDON_PREFIX = "addon:"`, `LAYOUT_PREFIX = "layout:"`, `KNOWN_CATEGORIES = ("live", "series", "movies", "sports", "kids", "subtitles", "tools")`.
  - `class PresetError(ValueError)`.
  - `@dataclass(frozen=True) PresetAddon(id: str, category: str, name: str = "", replaces: Tuple[str, ...] = (), login_hint: str = "")` with property `label -> str` (`name or id`).
  - `@dataclass(frozen=True) SkinPart(id: str, settings: Dict[str, Union[str, bool]])`.
  - `@dataclass(frozen=True) Preset(id: str, name: str, description: str, version: str, kodi_min: str, kodi_max: str, addons: Tuple[PresetAddon, ...], skin: Optional[SkinPart], language: Dict[str, str], subtitles: Dict[str, str], kodi_settings: Dict[str, str], addon_layouts: Dict[str, Dict[str, str]])` (`eq=True`; never hashed).
  - `@dataclass(frozen=True) ChecklistRow(kind: str, key: str, subject: str)` — `kind` ∈ `"category" | "addon" | "skin" | "language" | "subtitles" | "kodi_settings" | "layout"`; `key` is the part key (`"category:<name>"` for category rows); `subject` is the category id, addon label, skin id, `locale.language` value, the setting count as text, or the layout addon's label.
  - `preset_from_dict(raw: Any) -> Preset`, `preset_to_dict(preset: Preset) -> Dict[str, Any]`, `parse_presets(data: bytes) -> Tuple[List[Preset], List[str]]`, `dump_presets(presets: List[Preset]) -> bytes`, `presets_for_kodi(presets: List[Preset], kodi_version: str) -> List[Preset]`, `majors_with_presets(presets: List[Preset]) -> List[int]`, `find_preset(presets: List[Preset], preset_id: str) -> Optional[Preset]`, `find_update(presets: List[Preset], preset_id: str, installed_version: str) -> Optional[Preset]`, `part_keys(preset: Preset) -> List[str]`, `select_parts(preset: Preset, ticked: Iterable[str]) -> Preset`, `category_order(preset: Preset) -> List[str]`, `language_resource(preset: Preset) -> str`, `install_order(preset: Preset) -> List[str]`, `checklist_rows(preset: Preset) -> List[ChecklistRow]`, `ticked_from_rows(rows: List[ChecklistRow], selected: Iterable[int]) -> Set[str]`.
  - `vagval.PRESETS_URL`, `vagval.CATEGORIES_URL`, `vagval.DNS_HELP_URL` (values in Global Constraints).
  - `tests/helpers.py`: `preset_dict(**over) -> dict` (below).

Validation rules (`preset_from_dict` raises `PresetError` naming the field):
- document `{"schema": 1, "presets": [...]}`; anything else (not JSON, not an object, other schema, `presets` not a list) → `parse_presets` raises `PresetError`. A bad preset is left out with a problem `"preset <n> (<id or ?>): <reason>"`; duplicate preset ids leave out the later one.
- `id` matches `[a-z0-9][a-z0-9._-]{0,63}`; `name` non-empty; `description` optional string; `version` matches `[0-9]+(\.[0-9]+){0,3}`; `kodi` is `{"min": non-empty, "max": non-empty}`.
- `addons`: list (may be empty) of `{id, category, name?, replaces?, login_hint?}`; `id` and each `replaces` id match `[A-Za-z0-9_][A-Za-z0-9._-]*` (no path parts); `category` matches `[a-z0-9_-]{1,32}`; ids unique case-insensitively; an addon may not replace itself.
- `skin`: absent/`null` or `{"id": "skin.*", "settings": {id: str | bool}}`.
- `language`: `{}` or keys `locale.*` other than `locale.subtitlelanguage`, string values, must include `locale.language` starting with `resource.language.`.
- `subtitles`: keys `subtitles.*` or `locale.subtitlelanguage`, string values.
- `kodi_settings`: string values; keys not `locale.*`, not `subtitles.*`, not `lookandfeel.skin` (message names "language part", "subtitles part" or "skin part").
- No key in `language`/`subtitles`/`kodi_settings` may match `rules.is_excluded_setting` (message contains "device or remote-access").
- `addon_layouts`: `{addon id: {setting id: str}}`.
- `part_keys` order: addon rows grouped by `category_order` (first appearance in `addons`), preset order inside a group; then `skin`, `language`, `subtitles`, `kodi_settings` when non-empty; then `layout:<id>` in `addon_layouts` order.
- `install_order`: `language_resource` (if any), skin id (if any), then addon ids grouped by `category_order`, preset order inside a group.
- `ticked_from_rows`: a selected non-category row counts unless it sits under a category row that is not selected (an unticked header drops its whole group).

- [ ] **Step 1: Write `preset_dict` and the failing tests**

`tests/helpers.py`:
```python
def preset_dict(**over) -> dict:
    """One valid preset (Kodi 21) as presets.json holds it; keyword arguments replace top-level keys."""
    doc = {
        "id": "confluence-gr", "name": "Confluence GR", "description": "Confluence, Greek subtitles, Umbrella",
        "version": "1.0.0", "kodi": {"min": "21.0.0", "max": "21.89.99"},
        "addons": [
            {"id": "plugin.video.alivegr", "category": "live", "name": "AliveGR", "replaces": ["plugin.video.AliveGR"]},
            {"id": "plugin.video.umbrella", "category": "movies", "name": "Umbrella",
             "login_hint": "Open Umbrella \u2192 Settings \u2192 Accounts to sign in to Real-Debrid"},
            {"id": "service.subtitles.greeksubs", "category": "subtitles", "name": "GreekSubs"},
        ],
        "skin": {"id": "skin.confluence", "settings": {"autoscroll": True, "homemenunoradiobutton": False}},
        "language": {"locale.language": "resource.language.el_gr", "locale.country": "Greece"},
        "subtitles": {"subtitles.languages": "Greek,English", "subtitles.fontsize": "44",
                      "subtitles.colorpick": "FFFFF44F", "subtitles.tv": "service.subtitles.greeksubs",
                      "locale.subtitlelanguage": "Greek"},
        "kodi_settings": {"general.addonupdates": "0", "lookandfeel.font": "Arial"},
        "addon_layouts": {"plugin.video.umbrella": {"sources.timeout": "30", "appearance.theme": "1"}},
    }
    doc.update(over)
    return doc
```
`tests/test_presets.py` (helper `doc(*p) = json.dumps({"schema": 1, "presets": list(p)}, ensure_ascii=False).encode("utf-8")`):
```python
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
    bad = preset_dict(id="bad"); del bad["version"]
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

def test_round_trip_keeps_greek_text_and_types():  # Review Focus 3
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

def test_checklist_rows_group_addons_under_category_rows():
    rows = checklist_rows(preset_from_dict(preset_dict()))
    assert [r.kind for r in rows] == ["category", "addon", "category", "addon", "category", "addon",
                                      "skin", "language", "subtitles", "kodi_settings", "layout"]
    assert (rows[0].key, rows[0].subject) == ("category:live", "live")
    assert (rows[1].key, rows[1].subject) == ("addon:plugin.video.alivegr", "AliveGR")
    assert rows[9].subject == "2" and rows[10].subject == "Umbrella"

def test_unticked_category_row_drops_its_whole_group():
    p = preset_from_dict(preset_dict()); rows = checklist_rows(p)
    assert ticked_from_rows(rows, range(1, len(rows))) == set(part_keys(p)) - {"addon:plugin.video.alivegr"}

def test_ticked_category_row_keeps_individual_choices():
    p = preset_from_dict(preset_dict()); rows = checklist_rows(p)
    assert "addon:plugin.video.alivegr" not in ticked_from_rows(rows, [0] + list(range(2, len(rows))))
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_presets.py -q`
Expected: FAIL (`ModuleNotFoundError: vagval.core.presets`).

- [ ] **Step 3: Implement `vagval/core/presets.py` and the URLs**

Signatures and rules as in **Interfaces**; `dump_presets` writes `{"schema": 1, "presets": [...]}` with `indent=2, ensure_ascii=False` and a trailing newline; `preset_to_dict` omits `name`, `replaces`, `login_hint` of an addon when empty and writes `"skin": null` when absent. Add the three URLs to `vagval/__init__.py`.

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_presets.py tests/test_core_isolation.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/lib/vagval/core/presets.py matrix/plugin.program.vagval/resources/lib/vagval/__init__.py tests/test_presets.py tests/helpers.py
git commit -m "wizard: preset catalog model, validation, part keys, checklist rows and install order" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Remote documents with cache and bundled fallback (spec §6.6)

**Files:**
- Create: `matrix/plugin.program.vagval/resources/lib/vagval/core/remote.py`, `tests/test_remote.py`
- Modify: `matrix/plugin.program.vagval/resources/lib/vagval/core/record.py` (`WizardPaths.cache`), `tests/test_record.py`

**Interfaces:**
- Consumes: `fs.FS`, `download.DownloadError`.
- Produces:
  - `vagval.core.remote.load_document(fs: FS, fetch: Callable[[], bytes], parse: Callable[[bytes], T], cache_path: str, bundled_path: Optional[str]) -> Tuple[Optional[T], str, str]` returning `(document, source, fetch_error)`: `source` ∈ `"network" | "cache" | "bundled" | ""`; `fetch_error` is `""` when the fetch worked and parsed, the `DownloadError.reason` (`"network"`, `"http_404"`, …) or `"network"` for an `OSError`, or `"invalid"` when the fetched bytes did not parse. Order: fetch+parse (then write the fetched bytes to `cache_path`; a cache write failure is ignored) → cache+parse → bundled+parse → `(None, "", fetch_error)`. Any exception from `parse` counts as "did not parse"; the cache is written only after a successful parse.
  - `WizardPaths.cache: str` = `<data>/cache` (new last field, set in `from_home`). Cache files are named after the document: `presets.json`, `keepmap.json`, `dns-help.json`.

- [ ] **Step 1: Write the failing tests**

`tests/test_remote.py` (helpers: `parse_json = lambda b: json.loads(b.decode("utf-8"))`; `def boom(reason): raise DownloadError(reason)`):
```python
def test_fetched_document_is_parsed_and_cached(tmp_path):
    cache = str(tmp_path / "cache" / "x.json")
    assert load_document(LocalFS(), lambda: b'{"a": 1}', parse_json, cache, None) == ({"a": 1}, "network", "")
    assert read(cache) == b'{"a": 1}'

def test_network_failure_uses_the_cache(tmp_path):
    cache = tmp_path / "x.json"; cache.write_bytes(b'{"a": 2}')
    assert load_document(LocalFS(), lambda: boom("network"), parse_json, str(cache), None) == ({"a": 2}, "cache", "network")

def test_captive_portal_html_falls_back_to_cache_and_keeps_it(tmp_path):  # Review Focus 2
    cache = tmp_path / "x.json"; cache.write_bytes(b'{"a": 2}')
    got = load_document(LocalFS(), lambda: b"<html>Log in to the Wi-Fi</html>", parse_json, str(cache), None)
    assert got == ({"a": 2}, "cache", "invalid") and cache.read_bytes() == b'{"a": 2}'

def test_no_cache_uses_the_bundled_copy(tmp_path):
    bundled = tmp_path / "b.json"; bundled.write_bytes(b'{"a": 3}')
    assert load_document(LocalFS(), lambda: boom("http_404"), parse_json, str(tmp_path / "none.json"),
                         str(bundled)) == ({"a": 3}, "bundled", "http_404")

def test_a_damaged_cache_is_skipped_for_the_bundled_copy(tmp_path): ...  # cache holds b"{" → source "bundled"

def test_nothing_usable_returns_none(tmp_path):
    assert load_document(LocalFS(), lambda: boom("network"), parse_json, str(tmp_path / "c"), None) == (None, "", "network")

def test_a_cache_that_cannot_be_written_still_returns_the_document(tmp_path):
    assert load_document(FailingFS(1), lambda: b'{"a": 1}', parse_json, str(tmp_path / "c"), None)[:2] == ({"a": 1}, "network")
```
`tests/test_record.py`: `test_paths_name_the_cache_folder`: `WizardPaths.from_home(h).cache == os.path.join(h, "userdata", "addon_data", ADDON_ID, "cache")`.

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_remote.py tests/test_record.py -q`
Expected: FAIL (`vagval.core.remote` missing; no `cache` attribute).

- [ ] **Step 3: Implement `load_document` and `WizardPaths.cache`**

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_remote.py tests/test_record.py tests/test_core_isolation.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/lib/vagval/core/remote.py matrix/plugin.program.vagval/resources/lib/vagval/core/record.py tests/test_remote.py tests/test_record.py
git commit -m "wizard: fetch small JSON documents with a last-good cache and a bundled fallback" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Preset marker, install record and first-start hooks (spec §6.4 Phase A step 3.3, Phase B resumability)

**Files:**
- Modify: `matrix/plugin.program.vagval/resources/lib/vagval/core/record.py`, `matrix/plugin.program.vagval/resources/lib/vagval/core/firstrun.py`
- Test: `tests/test_record.py`, `tests/test_firstrun.py`

**Interfaces:**
- Consumes: v2 `record.read_json/write_json/_load/_is/_remove`, `firstrun._interrupted/_apply_finished/_display_name/setup_unfinished`.
- Produces (in `vagval.core.record`):
  - `WizardPaths.preset_marker: str` = `<data>/preset_pending.json` (new last field).
  - `PRESET_LOGINS = "preset_logins.json"` — in `paths.keep`: the logins a smart reset saved for Phase B. v2's `_drop_saved_logins` never touches it.
  - `InstallRecord` gains `parts: List[str] = field(default_factory=list)` and `failed_parts: List[str] = field(default_factory=list)`. For a preset, `build_id` holds the preset id (field name kept from v2), `addons` the ids it installed.
  - `@dataclass PresetMarker(preset_id: str, name: str, version: str, mode: str, parts: List[str], preset: Dict[str, Any], done: List[str] = field(default_factory=list), failed: List[str] = field(default_factory=list), attempts: int = 0, applied_at: str = "")` — `mode` ∈ `"on_top" | "smart"`; `preset` is `presets.preset_to_dict(select_parts(...))`, so Phase B needs no network catalog and is immune to catalog changes; `done` holds finished Phase B step keys; `failed` holds failure strings (Task 9); `applied_at` is set to the `started_at` of the smart reset's `applying.json` once the removal has finished (`""` before that, and always `""` for On top).
  - `read_preset_marker(fs: FS, paths: WizardPaths) -> Optional[PresetMarker]`, `write_preset_marker(fs: FS, paths: WizardPaths, marker: PresetMarker) -> None`, `clear_preset_marker(fs: FS, paths: WizardPaths) -> None` (raises `OSError` when it stays).
  - `_is` accepts `Dict[str, Any]` (value must be a `dict`).
- Produces (in `vagval.core.firstrun`): `_apply_finished` also returns True when the preset marker's `applied_at` equals `applying.started_at`; `_interrupted` also clears the preset marker (quietly) when it reports an interrupted apply; `_display_name` returns `"FULL reset"` for `build_id == "full-reset"`; `setup_unfinished` is also True when `paths.preset_marker` exists.

- [ ] **Step 1: Write the failing tests**

`tests/test_record.py`:
```python
def test_preset_marker_round_trip_keeps_greek_text(tmp_path):
    fs, paths = LocalFS(), WizardPaths.from_home(str(tmp_path))
    m = PresetMarker("confluence-gr", "Ελληνικό", "1.0.0", "smart", ["skin"], {"id": "confluence-gr", "name": "Ελληνικό"},
                     done=["repository"], failed=["install:x"], attempts=1, applied_at="2026-12-19 10:00:00")
    write_preset_marker(fs, paths, m)
    assert read_preset_marker(fs, paths) == m and "Ελληνικό".encode("utf-8") in read(paths.preset_marker)

def test_marker_whose_preset_is_not_an_object_reads_as_none(tmp_path): ...   # "preset": "x" → None
def test_clear_preset_marker_when_missing_is_fine(tmp_path): ...
def test_install_record_reads_v2_files_without_parts(tmp_path):
    # write a v2-style install.json (no parts/failed_parts) → read_record(...).parts == [] and .failed_parts == []
def test_paths_name_the_marker(tmp_path):
    assert WizardPaths.from_home(str(tmp_path)).preset_marker.endswith(os.path.join(ADDON_ID, "preset_pending.json"))
```
`tests/test_firstrun.py` (use the file's `FakeOps`; `S = "2026-12-19 10:00:00"`):
```python
def test_applying_left_by_a_finished_smart_reset_is_a_leftover(tmp_path):
    # write_applying(Applying("confluence-gr", "1.0.0", <existing backup zip>, S)); write_preset_marker(..., applied_at=S)
    result = run_first_start(fs, paths, ops, KM, restore=restores.append)
    assert result is None and not os.path.exists(paths.applying) and ops.asked_restore == []
    assert read_preset_marker(fs, paths) is not None

def test_smart_reset_interrupted_during_removal_offers_the_backup(tmp_path):
    # same, but marker applied_at "" → ops.asked_restore == ["confluence-gr"]; marker removed

def test_setup_unfinished_when_a_preset_marker_waits(tmp_path):
    # only preset_pending.json present → setup_unfinished(fs, paths) is True

def test_interrupted_full_reset_is_named_full_reset(tmp_path):
    # Applying("full-reset", "20261219-100000", <existing backup>, S), no marker → ops.asked_restore == ["FULL reset"]
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_record.py tests/test_firstrun.py -q`
Expected: FAIL (`PresetMarker` missing; leftover not recognised).

- [ ] **Step 3: Implement the record and first-start changes** (as in **Interfaces**)

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_record.py tests/test_firstrun.py tests/test_installer.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/lib/vagval/core/record.py matrix/plugin.program.vagval/resources/lib/vagval/core/firstrun.py tests/test_record.py tests/test_firstrun.py
git commit -m "wizard: preset marker and record fields; first start tells a finished smart reset from an interrupted one" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Smart and FULL removal (spec §6.4a)

**Files:**
- Modify: `matrix/plugin.program.vagval/resources/lib/vagval/core/reset.py`, `matrix/plugin.program.vagval/resources/lib/vagval/core/overlay.py`, `matrix/plugin.program.vagval/resources/lib/vagval/core/rules.py`, `tests/helpers.py`
- Create: `tests/test_reset.py`
- Test: `tests/test_overlay.py`, `tests/test_rules.py`

**Interfaces:**
- Consumes: `reset.wipe_home`, `reset.ApplyReport`, `reset.BROKEN_SUFFIX` (Task 2); `rules.PROTECTED_ADDONS`, `rules.is_binary_addon`; `maintenance.clear_cache`, `maintenance.clear_packages`, `maintenance.clear_thumbnails`; `presets.Preset`, `presets.part_keys`, `ADDON_PREFIX`, `PART_SKIN`, `PART_LANGUAGE`.
- Produces:
  - `rules.is_device_setting(setting_id: str) -> bool` — matches `DEVICE_SETTING_PATTERNS` only.
  - `overlay.device_settings_only(guisettings_xml: Optional[bytes]) -> bytes` — a guisettings.xml holding only the settings `is_device_setting` names, each with its text and `default` mark as they were, laid out like `merge_overlay`; `<settings version="2" />` (with the `<?xml version="1.0" encoding="utf-8"?>` declaration) for `None`/blank; raises `ValueError` for unusable XML.
  - In `vagval.core.reset`:
    - `@dataclass(frozen=True) AddonInfo(addon_id: str, folder: str, requires: Tuple[str, ...], binary: bool, readable: bool = True)`.
    - `installed_addons(fs: FS, home: str) -> Dict[str, AddonInfo]` — lower-cased addon id → info for every folder under `home/addons/` holding an `addon.xml` (`packages` and `temp` skipped); `requires` lists every `<requires><import addon=…>` in order, optional ones included; an `addon.xml` that cannot be read or parsed gives `AddonInfo(folder, folder, (), False, readable=False)` keyed by the lower-cased folder name.
    - `dependency_closure(roots: Iterable[str], installed: Dict[str, AddonInfo]) -> Set[str]` (algorithm below).
    - `@dataclass(frozen=True) KeepChoice(skin: str = "", languages: bool = False, addons: Tuple[str, ...] = ())`.
    - `keep_choice_for(preset: Preset, ticked: Iterable[str], current_skin: str) -> KeepChoice` — `skin = current_skin` unless `"skin"` is ticked; `languages = "language" not in ticked`; `addons` = the preset's addon ids whose `addon:<id>` is not ticked, in preset order.
    - `smart_keep(installed: Dict[str, AddonInfo], choice: KeepChoice) -> Set[str]` — lower-cased ids: `dependency_closure(PROTECTED_ADDONS + every binary or unreadable installed id + [choice.skin] + (every installed id starting with "resource.language." if choice.languages) + choice.addons)` plus the binary and unreadable ids themselves.
    - `smart_preview(installed: Dict[str, AddonInfo], keep: Set[str]) -> Tuple[List[str], List[str]]` — `(removed, kept)`: addon ids (as `addon.xml` spells them) not in `keep`, and ids in `keep` that are neither protected nor binary nor unreadable; both sorted case-insensitively.
    - `smart_remove(fs: FS, home: str, temp: str, keep: Set[str]) -> ApplyReport` — removes every `addons/<folder>` whose lower-cased id (or folder name, for a folder without `addon.xml`) is not in `keep`, every `userdata/addon_data/<name>` not in `keep` (the wizard's own folder always stays), empties `addons/packages/` and `addons/temp/`, runs `clear_thumbnails(fs, home)` and `clear_cache(fs, temp)`. It touches nothing else: `guisettings.xml`, `favourites.xml`, `sources.xml`, keymaps, playlists, profiles, `advancedsettings.xml` and every `userdata/Database/*.db` except `Textures*` stay (library and watched history kept). `removed_addons` lists the removed ids; files that would not go are in `locked`.
    - `full_remove(fs: FS, home: str, temp: str) -> ApplyReport` — `wipe_home` (every addon except protected and binary ones; all of userdata except `guisettings.xml`, `profiles.xml`, `profiles/`, `peripheral_data/`, the wizard's data and the Addons DB; locked databases emptied), then rewrites `userdata/guisettings.xml` as `device_settings_only(existing)` (an unparseable one is first kept as `guisettings.xml.vagval-broken` and replaced by `device_settings_only(None)`), then `clear_cache(fs, temp)`.
  - `tests/helpers.py`: `make_reset_home(root: Path) -> Tuple[str, str]` writing the Kodi home into `root/"home"` and Kodi's temp folder into `root/"temp"` and returning `(home, temp)` as strings — the same layout `FakeKodi.reset(root)` uses, so router tests call `make_reset_home(Path(fakes.root))`.

Dependency closure (the algorithm the tests don't pin alone):
```python
def dependency_closure(roots, installed):
    seen = set()  # type: Set[str]
    queue = [r.lower() for r in roots if r]
    while queue:
        current = queue.pop()
        if current in seen or current not in installed:
            continue  # ids Kodi bundles (xbmc.python, skin.estuary) are not in home/addons and never enter
        seen.add(current)
        queue.extend(req.lower() for req in installed[current].requires)
    return seen
```

`make_reset_home(root)` writes (addon.xml bodies are minimal `<addon id=… version="1.0.0"><requires>…</requires></addon>`):
- addons: `plugin.program.vagval` (requires `script.module.certifi`), `repository.vagval` (fixture), `script.module.certifi`, `inputstream.adaptive` (fixture + `inputstream.adaptive.dll`), `skin.confluence` (requires `script.module.skinhelper`), `script.module.skinhelper`, `resource.language.el_gr`, `plugin.video.alivegr` (requires `script.module.tulip`, `resource.images.alivegr.artwork`), `script.module.tulip` (requires `script.module.six`), `script.module.six`, `resource.images.alivegr.artwork`, `plugin.video.umbrella` (requires `xbmc.python`, `script.module.requests`, `script.module.cocoscrapers` optional), `script.module.requests`, `script.module.cocoscrapers`, `plugin.video.seren` (fixture), `broken.addon/addon.xml` = `b"<addon id="`, `no.addon.xml/readme.txt`, `packages/old.zip`.
- userdata: `guisettings.xml` with `audiooutput.audiodevice` = `ALSA:hw`, `videoscreen.resolution` (default="true") `16`, `locale.language` = `resource.language.el_gr`, `lookandfeel.skin` = `skin.confluence`, `services.webserver` = `true`; `favourites.xml`, `sources.xml`, `keymaps/keyboard.xml`; `Database/Addons33.db` (ADDONS_DB_SCHEMA), `Database/MyVideos131.db`, `Database/MyMusic83.db`, `Database/Textures13.db`; `Thumbnails/0/a.jpg`; `addon_data/` for `plugin.video.umbrella`, `plugin.video.alivegr`, `skin.confluence`, `inputstream.adaptive`, `plugin.video.gone` (leftover), `plugin.video.seren` (`settings.xml` with `trakt.auth` = `T`), `plugin.program.vagval` (`keep.txt`).
- temp (`root/temp`): `cache.tmp`, `kodi.log`.

- [ ] **Step 1: Write the failing tests**

`tests/test_rules.py`: `test_is_device_setting_is_the_device_list_only` — `audiooutput.audiodevice`, `videoscreen.resolution`, `subtitles.custompath` True; `services.webserver`, `locale.language` False.
`tests/test_overlay.py`:
```python
def test_device_settings_only_keeps_device_entries_with_their_marks():
    xml = (b'<settings version="2"><setting id="audiooutput.audiodevice">ALSA:hw</setting>'
           b'<setting id="videoscreen.resolution" default="true">16</setting>'
           b'<setting id="locale.language">resource.language.el_gr</setting>'
           b'<setting id="services.webserver">true</setting></settings>')
    out = ET.fromstring(device_settings_only(xml))
    assert [(s.get("id"), s.text, s.get("default")) for s in out] == [
        ("audiooutput.audiodevice", "ALSA:hw", None), ("videoscreen.resolution", "16", "true")]

def test_device_settings_only_of_nothing_is_an_empty_settings_file():
    root = ET.fromstring(device_settings_only(None)); assert (root.tag, root.get("version"), len(root)) == ("settings", "2", 0)

def test_device_settings_only_refuses_unusable_xml():
    with pytest.raises(ValueError): device_settings_only(b"<settings")
```
`tests/test_reset.py` (`home, temp = make_reset_home(tmp_path)`, `fs = LocalFS()`, `info = installed_addons(fs, home)`):
```python
def test_installed_addons_reads_ids_requires_binary_and_unreadable(tmp_path):
    assert info["plugin.video.umbrella"].requires == ("xbmc.python", "script.module.requests", "script.module.cocoscrapers")
    assert info["inputstream.adaptive"].binary and not info["broken.addon"].readable
    assert "no.addon.xml" not in info and "packages" not in info and len(info) == 16

def test_dependency_closure_follows_installed_requires_only(tmp_path):
    assert dependency_closure(["plugin.video.alivegr"], info) == {
        "plugin.video.alivegr", "script.module.tulip", "script.module.six", "resource.images.alivegr.artwork"}

def test_dependency_closure_survives_a_cycle():
    a = AddonInfo("a.x", "a.x", ("b.x",), False); b = AddonInfo("b.x", "b.x", ("a.x",), False)
    assert dependency_closure(["a.x"], {"a.x": a, "b.x": b}) == {"a.x", "b.x"}

def test_keep_choice_for_unticked_parts():
    p = preset_from_dict(preset_dict())
    assert keep_choice_for(p, {"addon:plugin.video.umbrella", "language"}, "skin.confluence") == KeepChoice(
        skin="skin.confluence", languages=False, addons=("plugin.video.alivegr", "service.subtitles.greeksubs"))
    assert keep_choice_for(p, part_keys(p), "skin.confluence") == KeepChoice()
    assert keep_choice_for(preset_from_dict(preset_dict(skin=None)), [], "skin.x").skin == "skin.x"

def test_smart_keep_always_keeps_wizard_repo_certifi_binary_and_unreadable(tmp_path):
    assert smart_keep(info, KeepChoice()) == {"plugin.program.vagval", "repository.vagval", "script.module.certifi",
                                              "inputstream.adaptive", "broken.addon"}

def test_smart_keep_keeps_unticked_skin_languages_and_rows_with_their_dependencies(tmp_path):
    keep = smart_keep(info, KeepChoice(skin="skin.confluence", languages=True, addons=("plugin.video.alivegr",)))
    assert {"skin.confluence", "script.module.skinhelper", "resource.language.el_gr", "plugin.video.alivegr",
            "script.module.tulip", "script.module.six", "resource.images.alivegr.artwork"} <= keep
    assert "plugin.video.umbrella" not in keep

def test_smart_keep_compares_ids_case_insensitively():  # Review Focus 1
    old = AddonInfo("plugin.video.AliveGR", "plugin.video.AliveGR", (), False)
    assert "plugin.video.alivegr" in smart_keep({"plugin.video.alivegr": old}, KeepChoice(addons=("plugin.video.alivegr",)))

def test_smart_preview_lists_removed_and_user_kept_addons(tmp_path):
    removed, kept = smart_preview(info, smart_keep(info, KeepChoice(addons=("plugin.video.alivegr",))))
    assert removed == ["plugin.video.seren", "plugin.video.umbrella", "resource.language.el_gr", "script.module.cocoscrapers",
                       "script.module.requests", "script.module.skinhelper", "skin.confluence"]
    assert kept == ["plugin.video.alivegr", "resource.images.alivegr.artwork", "script.module.six", "script.module.tulip"]

def test_smart_remove_removes_addons_and_their_data_but_keeps_the_library(tmp_path):
    before = read(os.path.join(home, "userdata", "guisettings.xml"))
    report = smart_remove(fs, home, temp, smart_keep(info, KeepChoice(addons=("plugin.video.alivegr",))))
    gone = ["addons/plugin.video.umbrella", "addons/skin.confluence", "addons/no.addon.xml", "addons/packages/old.zip",
            "userdata/addon_data/plugin.video.umbrella", "userdata/addon_data/skin.confluence",
            "userdata/addon_data/plugin.video.gone", "userdata/Thumbnails/0/a.jpg", "userdata/Database/Textures13.db"]
    stay = ["addons/plugin.video.alivegr", "addons/inputstream.adaptive", "addons/broken.addon",
            "userdata/addon_data/plugin.video.alivegr", "userdata/addon_data/plugin.program.vagval/keep.txt",
            "userdata/addon_data/inputstream.adaptive", "userdata/Database/MyVideos131.db", "userdata/Database/MyMusic83.db",
            "userdata/Database/Addons33.db", "userdata/favourites.xml", "userdata/sources.xml", "userdata/keymaps/keyboard.xml"]
    assert not [p for p in gone if os.path.exists(os.path.join(home, p))]
    assert not [p for p in stay if not os.path.exists(os.path.join(home, p))]
    assert read(os.path.join(home, "userdata", "guisettings.xml")) == before
    assert not os.path.exists(os.path.join(temp, "cache.tmp")) and os.path.exists(os.path.join(temp, "kodi.log"))
    assert sorted(report.removed_addons) == ["plugin.video.seren", "plugin.video.umbrella", "resource.language.el_gr",
        "script.module.cocoscrapers", "script.module.requests", "script.module.skinhelper", "skin.confluence"]

def test_smart_remove_reports_locked_files_and_carries_on(tmp_path):
    # LockingFS({"settings.xml"}) on addon_data/plugin.video.umbrella → its path in report.locked; addons/plugin.video.umbrella gone

def test_full_remove_leaves_only_protected_binary_and_device_settings(tmp_path):
    original = read(os.path.join(home, "userdata", "guisettings.xml"))
    full_remove(fs, home, temp)
    assert sorted(os.listdir(os.path.join(home, "addons"))) == ["broken.addon", "inputstream.adaptive",
        "plugin.program.vagval", "repository.vagval", "script.module.certifi"]
    assert sorted(os.listdir(os.path.join(home, "userdata"))) == ["Database", "addon_data", "guisettings.xml"]
    assert os.listdir(os.path.join(home, "userdata", "Database")) == ["Addons33.db"]
    assert read(os.path.join(home, "userdata", "guisettings.xml")) == device_settings_only(original)

def test_full_remove_with_a_broken_guisettings_keeps_it_aside(tmp_path):
    # guisettings.xml = b"<settings" → guisettings.xml.vagval-broken == b"<settings"; guisettings.xml == device_settings_only(None)
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_reset.py tests/test_overlay.py tests/test_rules.py -q`
Expected: FAIL (names missing).

- [ ] **Step 3: Implement** `is_device_setting`, `device_settings_only`, and the `reset.py` functions and `make_reset_home` as in **Interfaces**.

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_reset.py tests/test_overlay.py tests/test_rules.py tests/test_apply.py tests/test_core_isolation.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/lib/vagval/core/{reset,overlay,rules}.py tests/test_reset.py tests/test_overlay.py tests/test_rules.py tests/helpers.py
git commit -m "wizard: smart reset keep set with dependency closure, smart and FULL removal, device-only guisettings" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Phase A — `start_preset` and `full_reset` (spec §6.4 Phase A, §6.4a)

**Files:**
- Modify: `matrix/plugin.program.vagval/resources/lib/vagval/core/installer.py`
- Create: `tests/test_start_preset.py`

**Interfaces:**
- Consumes: `installer.make_backup`, `_unfinished_install`, `_roll_back`, `_finish`, `_drop_saved_logins`, `KEEP_LOGINS`; `package.estimate_size`; `space.check_space`; `keepmap.collect_logins`, `StoreUnreadableError`; `record.Applying`, `write_applying`, `PresetMarker`, `write_preset_marker`, `clear_preset_marker`, `PRESET_LOGINS`, `read_record`; `presets.Preset`, `part_keys`, `select_parts`, `preset_to_dict`; `reset.installed_addons`, `keep_choice_for`, `smart_keep`, `smart_remove`, `full_remove`, `ApplyReport`; `versions.in_range`.
- Produces (in `vagval.core.installer`):
  - `PRESET_MODES = ("on_top", "smart")`, `FULL_RESET_ID = "full-reset"`, `STAGES = ("check", "backup", "reset", "install")`.
  - `InstallEnv` gains `temp: str = ""` (Kodi's temp folder; last field, default keeps old constructors working).
  - `start_preset(env: InstallEnv, preset: Preset, ticked: Iterable[str], mode: str, current_skin: str) -> InstallOutcome`:
    1. unknown mode → `ValueError`; `_unfinished_install` refusal; Kodi range (`"kodi_version"`, detail `"Kodi <v> is outside <min>–<max>"`); `ticked ∩ part_keys(preset)` empty → `InstallOutcome(False, "nothing_ticked")`.
    2. marker `PresetMarker(preset.id, preset.name, preset.version, mode, [k for k in part_keys(preset) if k in ticked], preset_to_dict(select_parts(preset, ticked)))`.
    3. `on_top`: write the marker (an older marker is replaced) → `InstallOutcome(True)`. Nothing else changes.
    4. `smart`: backup need `estimate_size(fs, home, "backup", km)`; `check_space(free, 0, need) != "ok"` → `"no_space"` (a reset never runs without its backup); `make_backup(env, "auto")` → `"backup_failed"`; `collect_logins` → `"logins_unreadable"`; write the logins to `keep/PRESET_LOGINS` → `"save_failed"`; write the marker (`applied_at=""`) and `Applying(preset.id, preset.version, backup, started_at)` → `"save_failed"`; progress stage `"reset"`; `smart_remove(fs, home, env.temp, smart_keep(installed_addons(fs, home), keep_choice_for(preset, ticked, current_skin)))` — any exception → `_roll_back(env, backup, record_bytes, exc)` (`"apply_failed_restored"`/`"apply_failed"`); rewrite the marker with `applied_at=started_at`; `_finish(env)`; return `InstallOutcome(True, detail=<warnings>, backup=backup, report=<ApplyReport>)`.
  - `full_reset(env: InstallEnv) -> InstallOutcome`: `_unfinished_install`; backup space (`"no_space"`); `make_backup(env, "auto")`; `Applying(FULL_RESET_ID, <backup stamp>, backup, started_at)`; stage `"reset"`; `full_remove(fs, home, env.temp)` (exception → `_roll_back`); then remove `install.json`, the preset marker, `pending.json`, `keep/pending_logins.json`, `keep/PRESET_LOGINS`, `keep/KEEP_LOGINS` (a FULL reset carries no logins forward: they would be written into `addon_data` of addons that are gone; the automatic backup holds them); `_finish(env)`; `InstallOutcome(True, backup=backup, report=...)`.
  - `installer` calls `smart_remove`/`full_remove` through names imported into its own module, so tests can monkeypatch `installer.smart_remove`/`installer.full_remove`.

- [ ] **Step 1: Write the failing tests**

`tests/test_start_preset.py` (`home, temp = make_reset_home(tmp_path / "k")`; `env = InstallEnv(fs=LocalFS(), paths=WizardPaths.from_home(home), kodi_version="21.3.0", free_bytes=lambda: 10 * 1024**3, opener=lambda u, h: None, km=KM, ui=FakeUI(), now=Clock(), temp=temp)`; `p = preset_from_dict(preset_dict())`; `ALL_BUT_ALIVEGR = set(part_keys(p)) - {"addon:plugin.video.alivegr"}`; `snapshot(home)` = sorted relative paths + bytes outside `userdata/addon_data/plugin.program.vagval`):
```python
def test_on_top_writes_the_marker_and_changes_nothing_else(tmp_path):
    before = snapshot(home)
    out = start_preset(env, p, {"subtitles"}, "on_top", "skin.confluence")
    m = read_preset_marker(env.fs, env.paths)
    assert out.ok and out.backup == "" and (m.mode, m.parts, m.applied_at) == ("on_top", ["subtitles"], "")
    assert preset_from_dict(m.preset) == select_parts(p, {"subtitles"}) and snapshot(home) == before

def test_unknown_mode_raises(tmp_path):
    with pytest.raises(ValueError): start_preset(env, p, {"skin"}, "fresh", "")

def test_nothing_ticked_changes_nothing(tmp_path):
    assert start_preset(env, p, {"nonsense"}, "smart", "").reason == "nothing_ticked"

def test_wrong_kodi_is_refused(tmp_path):
    env.kodi_version = "20.2.0"; assert start_preset(env, p, {"skin"}, "on_top", "").reason == "kodi_version"

def test_unfinished_install_is_refused(tmp_path):
    write_applying(env.fs, env.paths, Applying("x", "1", "", "2026-12-19 09:00:00"))
    assert start_preset(env, p, {"skin"}, "on_top", "").reason == "unfinished_install"

def test_smart_reset_backs_up_saves_logins_removes_and_marks(tmp_path):
    out = start_preset(env, p, ALL_BUT_ALIVEGR, "smart", "skin.confluence")
    m = read_preset_marker(env.fs, env.paths)
    assert out.ok and os.path.basename(out.backup).startswith("auto-") and os.path.exists(out.backup)
    assert m.mode == "smart" and m.applied_at != "" and not os.path.exists(env.paths.applying)
    assert read_json(env.fs, os.path.join(env.paths.keep, PRESET_LOGINS)) == {"plugin.video.seren": {"trakt.auth": "T"}}
    assert os.path.isdir(os.path.join(home, "addons", "plugin.video.alivegr"))
    assert not os.path.exists(os.path.join(home, "addons", "plugin.video.umbrella"))
    assert env.ui.stages() == ["backup", "reset"]

def test_smart_reset_without_room_for_a_backup_is_refused(tmp_path):
    env.free_bytes = lambda: 1
    out = start_preset(env, p, ALL_BUT_ALIVEGR, "smart", "")
    assert out.reason == "no_space" and read_preset_marker(env.fs, env.paths) is None
    assert os.path.isdir(os.path.join(home, "addons", "plugin.video.umbrella"))

def test_smart_reset_with_unreadable_logins_stops_before_removing(tmp_path, monkeypatch):
    # monkeypatch installer.collect_logins to raise PermissionError(13, "Permission denied", "settings.xml") (as v2's
    # test_login_store_io_error_stops_before_apply) → reason "logins_unreadable", out.backup exists,
    # addons/plugin.video.umbrella still there, no marker, no keep/preset_logins.json

def test_a_removal_that_raises_restores_the_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "smart_remove", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    out = start_preset(env, p, ALL_BUT_ALIVEGR, "smart", "")
    assert out.reason == "apply_failed_restored" and read_pending(env.fs, env.paths).mode == "restore"

def test_full_reset_backs_up_then_wipes_and_forgets_the_preset(tmp_path):
    # write_record(...), write_json(pending_logins, {...}), write a preset marker
    out = full_reset(env)
    assert out.ok and os.path.exists(out.backup) and read_record(env.fs, env.paths) is None
    assert not any(os.path.exists(x) for x in (env.paths.pending_logins, env.paths.preset_marker, env.paths.applying))
    assert sorted(os.listdir(os.path.join(home, "addons"))) == ["broken.addon", "inputstream.adaptive",
        "plugin.program.vagval", "repository.vagval", "script.module.certifi"]

def test_full_reset_names_its_backup_while_it_removes(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(installer, "full_remove", lambda fs, h, t: seen.append(read_applying(fs, env.paths)) or ApplyReport([]))
    out = full_reset(env)
    assert (seen[0].build_id, seen[0].backup) == ("full-reset", out.backup)

def test_full_reset_without_room_for_a_backup_is_refused(tmp_path): ...   # reason "no_space", nothing removed
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_start_preset.py -q`
Expected: FAIL (`start_preset` missing).

- [ ] **Step 3: Implement `start_preset`, `full_reset`, `InstallEnv.temp`, `STAGES`** as in **Interfaces**.

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_start_preset.py tests/test_installer.py tests/test_firstrun.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/lib/vagval/core/installer.py tests/test_start_preset.py
git commit -m "wizard: Phase A for presets (on top, smart reset) and FULL reset, always behind an automatic backup" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: The `PresetOps` contract and its Kodi implementation

**Files:**
- Create: `matrix/plugin.program.vagval/resources/lib/vagval/core/presetrun.py` (contract part), `tests/test_presetrun.py`
- Modify: `matrix/plugin.program.vagval/resources/lib/vagval/kodi/env.py`, `tests/fakes/fakestate.py`, `tests/fakes/xbmc.py`, `tests/fakes/xbmcaddon.py`, `tests/helpers.py`
- Test: `tests/kodi/test_env.py`

**Interfaces:**
- Consumes: `firstrun.KodiOps`; v2 `env._rpc`, `env._accepted`, `KodiPlatformOps`.
- Produces:
  - In `vagval.core.presetrun`: `REPOSITORY_ID = "repository.vagval"`, `REPO_SETTLE_S = 10.0`, `PRESET_INSTALL_TIMEOUT_S = 300`;
    `class PresetOps(KodiOps)` with abstract `set_kodi_setting(self, setting_id: str, value: str) -> bool` (True when Kodi accepted it), `set_addon_setting(self, addon_id: str, setting_id: str, value: str) -> bool` (True only when Kodi reads the value back unchanged), `set_skin_setting(self, setting_id: str, value: Union[str, bool]) -> None`, `wait(self, seconds: float) -> bool` (True when Kodi is shutting down);
    `coerce_setting_value(current: Any, value: str) -> Any` — `bool` current → `value.strip().lower() == "true"`; `int` → `int(value)`; `float` → `float(value)`; `list` → `[]` for `""`, else each comma-separated item (`value.split(",")`, as `guisettings.xml` stores lists, e.g. `English,Greek`) coerced by the type of the current list's first item (`str` when empty); anything else → `value`. Raises `ValueError` for a number that does not parse. (Check `bool` before `int`.)
    `ensure_repository(ops: PresetOps) -> bool` — False when `not ops.has_addon(REPOSITORY_ID)`; else enable it if disabled, `ops.refresh_repos()`, `ops.wait(REPO_SETTLE_S)`, True.
  - `vagval.kodi.env.KodiPlatformOps(PresetOps)` implementing the four methods:
    - `set_kodi_setting`: `Settings.GetSettingValue {"setting": id}` → no `result.value` → False (no Set sent); `coerce_setting_value(current, value)` → `ValueError` → False; `Settings.SetSettingValue {"setting": id, "value": coerced}` → `_accepted`.
    - `set_addon_setting`: `addon = xbmcaddon.Addon(addon_id)`; `addon.setSetting(setting_id, value)`; return `addon.getSetting(setting_id) == value`; `RuntimeError` (Kodi's answer for an unknown addon) → False.
    - `set_skin_setting`: `True` → `Skin.SetBool(<id>)`; `False` → `Skin.Reset(<id>)`; a string → `Skin.SetString(<id>,"<value>")` with `\` → `\\` and `"` → `\"` inside the quotes.
    - `wait`: `self._monitor.waitForAbort(seconds)`.
  - Fakes: `STATE.kodi_settings: Dict[str, Any]` (Settings.GetSettingValue answers `{"result": {"value": v}}` for a known id, else Invalid params; Settings.SetSettingValue for a non-skin id stores the value when its JSON type matches the stored one's, else Invalid params); `STATE.addon_settings: Dict[Tuple[str, str], str]` and `STATE.addon_setting_rejects: Set[Tuple[str, str]]` (fake `xbmcaddon.Addon(id)` for an id other than the wizard and `xbmc.addon`: raises `RuntimeError` unless `id.lower() in STATE.installed`; `setSetting` stores unless rejected; `getSetting` reads it back, `""` when unset); `STATE.language = "en"` and `xbmc.getLanguage(format=0, region=False)` returning it, `xbmc.ISO_639_1 = 0`.
  - `tests/helpers.py`: `FakePresetOps(PresetOps)` — `__init__(self, platform="osx", present=(), installable=(), disabled=(), skin="skin.estuary", skin_ok=True, rejected_settings=(), rejected_addon_settings=(), abort_after_installs=None)`; records `install_calls: List[str]`, `enabled_calls: List[Tuple[str, bool]]`, `refreshed: int`, `waits: List[float]`, `kodi_set: List[Tuple[str, str]]`, `skin_set: List[str]`, `skin_settings: List[Tuple[str, Union[str, bool]]]`, `addon_settings: Dict[Tuple[str, str], str]`, `events: List[str]` (one entry per call, e.g. `"install:x"`, `"set:subtitles.fontsize"`, `"skin:skin.confluence"`, `"addon:plugin.video.umbrella:sources.timeout"`, `"enable:x:False"`, `"refresh"`), `summaries`; `has_addon` is exact membership of `present`; `install_addon` adds installable ids to `present`; `aborting()` turns True once `abort_after_installs` installs were made; `set_addon_setting` is False for an addon not present or a rejected pair.

- [ ] **Step 1: Write the failing tests**

`tests/test_presetrun.py`:
```python
@pytest.mark.parametrize("current, value, expected", [
    (True, "true", True), (False, "FALSE", False), (3, "38", 38), (1.5, "2.25", 2.25),
    (["English"], "Greek,English", ["Greek", "English"]), ([], "", []), ([1], "2,3", [2, 3]),
    ("x", "Ελληνικά", "Ελληνικά"), (None, "v", "v")])
def test_coerce_setting_value(current, value, expected):
    assert coerce_setting_value(current, value) == expected

def test_coerce_refuses_a_number_that_does_not_parse():
    with pytest.raises(ValueError): coerce_setting_value(3, "big")

def test_ensure_repository_enables_refreshes_and_waits():
    ops = FakePresetOps(present={"repository.vagval"}, disabled={"repository.vagval"})
    assert ensure_repository(ops) and ops.enabled_calls == [("repository.vagval", True)]
    assert (ops.refreshed, ops.waits) == (1, [10.0])

def test_ensure_repository_without_the_repository_is_false():
    ops = FakePresetOps(); assert not ensure_repository(ops) and ops.refreshed == 0
```
`tests/kodi/test_env.py`:
```python
def test_kodi_platform_ops_is_preset_ops():
    assert issubclass(KodiPlatformOps, PresetOps)

def test_set_kodi_setting_coerces_to_the_current_type(fakes):  # Review Focus 4
    fakes.kodi_settings = {"subtitles.languages": ["English"], "subtitles.fontsize": 28, "subtitles.overridefonts": False}
    ops = KodiPlatformOps()
    assert ops.set_kodi_setting("subtitles.languages", "Greek,English")
    assert fakes.jsonrpc[-1]["params"] == {"setting": "subtitles.languages", "value": ["Greek", "English"]}
    assert ops.set_kodi_setting("subtitles.fontsize", "44") and fakes.kodi_settings["subtitles.fontsize"] == 44
    assert ops.set_kodi_setting("subtitles.overridefonts", "true") and fakes.kodi_settings["subtitles.overridefonts"] is True

def test_set_kodi_setting_unknown_to_this_kodi_is_false(fakes):  # Review Focus 4
    assert not KodiPlatformOps().set_kodi_setting("subtitles.height", "38")
    assert [r["method"] for r in fakes.jsonrpc] == ["Settings.GetSettingValue"]

def test_set_kodi_setting_with_a_value_of_the_wrong_kind_is_false(fakes):
    fakes.kodi_settings = {"subtitles.fontsize": 28}
    assert not KodiPlatformOps().set_kodi_setting("subtitles.fontsize", "big")
    assert "Settings.SetSettingValue" not in [r["method"] for r in fakes.jsonrpc]

def test_set_kodi_setting_refused_by_kodi_is_false(fakes):
    fakes.kodi_settings = {"x.y": "a"}
    fakes.jsonrpc_replies["Settings.SetSettingValue"] = {"error": {"code": -32602, "message": "Invalid params."}}
    assert not KodiPlatformOps().set_kodi_setting("x.y", "b")

def test_set_addon_setting_goes_through_xbmcaddon_and_reads_back(fakes):
    fakes.installed["plugin.video.umbrella"] = True
    assert KodiPlatformOps().set_addon_setting("plugin.video.umbrella", "sources.timeout", "30")
    assert fakes.addon_settings[("plugin.video.umbrella", "sources.timeout")] == "30"

def test_set_addon_setting_for_an_unknown_addon_is_false(fakes):
    assert not KodiPlatformOps().set_addon_setting("plugin.video.nothere", "a", "1")

def test_set_addon_setting_that_does_not_read_back_is_false(fakes):
    fakes.installed["plugin.video.umbrella"] = True; fakes.addon_setting_rejects.add(("plugin.video.umbrella", "x"))
    assert not KodiPlatformOps().set_addon_setting("plugin.video.umbrella", "x", "1")

@pytest.mark.parametrize("value, builtin", [
    (True, "Skin.SetBool(autoscroll)"), (False, "Skin.Reset(autoscroll)"),
    ('Ταινίες, "νέες" (2026)', 'Skin.SetString(autoscroll,"Ταινίες, \\"νέες\\" (2026)")'),
    ("a\\b", 'Skin.SetString(autoscroll,"a\\\\b")')])
def test_set_skin_setting_builtins(fakes, value, builtin):  # Review Focus 3
    KodiPlatformOps().set_skin_setting("autoscroll", value)
    assert fakes.builtins[-1] == builtin

def test_wait_is_virtual_and_reports_shutdown(fakes):
    ops = KodiPlatformOps(); assert ops.wait(10) is False and fakes.waits == [10]
    fakes.abort_requested = True; assert ops.wait(1) is True
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_presetrun.py tests/kodi/test_env.py -q`
Expected: FAIL (`vagval.core.presetrun` missing).

- [ ] **Step 3: Implement** the contract in `presetrun.py`, the four methods in `env.py`, the fakes and `FakePresetOps`, as in **Interfaces**.

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_presetrun.py tests/kodi tests/test_core_isolation.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/lib/vagval/core/presetrun.py matrix/plugin.program.vagval/resources/lib/vagval/kodi/env.py tests/fakes tests/helpers.py tests/test_presetrun.py tests/kodi/test_env.py
git commit -m "wizard: PresetOps — Kodi settings by JSON-RPC with type coercion, addon settings through xbmcaddon, skin settings by builtins" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: Phase B — `run_preset_setup` (spec §6.4 Phase B)

**Files:**
- Modify: `matrix/plugin.program.vagval/resources/lib/vagval/core/presetrun.py`, `matrix/plugin.program.vagval/resources/lib/vagval/core/keepmap.py`
- Test: `tests/test_presetrun.py`, `tests/test_keepmap.py`

**Interfaces:**
- Consumes: Task 8's contract; `record.read_preset_marker/write_preset_marker/clear_preset_marker`, `read_record/write_record`, `InstallRecord`, `PRESET_LOGINS`, `read_json/write_json`; `presets.preset_from_dict`, `install_order`, `language_resource`, `part_keys`, `PresetError`; `reset.installed_addons`; `keepmap.restore_logins`; `firstrun.MAX_ATTEMPTS` (3).
- Produces:
  - In `vagval.core.keepmap`: `without_logins(addon_id: str, values: Dict[str, str], km: KeepMap) -> Dict[str, str]` (drops the setting ids the keepmap lists for that addon); `credential_problems(addon_id: str, values: Dict[str, str], km: KeepMap) -> List[str]` (sorted `"addon:setting"` for every keepmap-listed id with a non-empty value and every id matching `re.compile(r"token|secret|passw|apikey|api_key|auth|refresh|cookie|session", re.IGNORECASE)` whose value is non-empty and not `re.compile(r"(true|false|[+-]?\d+(\.\d+)?)\Z", re.IGNORECASE)` — v2's two patterns verbatim); `merge_settings_xml(existing: Optional[bytes], values: Dict[str, str]) -> bytes` (v2's `_restore_xml` body as a pure function: set or add each `<setting id>`, drop its `default` mark, honour a `value=` attribute; corrupt or missing → new `<settings version="2">`); `_restore_xml` uses it.
  - In `vagval.core.presetrun`:
    - `class SetupUI(ABC)`: `step(self, code: str, subject: str, done: int, total: int) -> None` — `code` ∈ `"repository" | "replace" | "install" | "settings" | "skin" | "layout" | "logins"`; never raises.
    - `@dataclass SetupResult(status: str, name: str, version: str, installed: List[str], failures: List[str], login_hints: List[Tuple[str, str]], retry: List[str], labels: Dict[str, str], notes: List[str] = field(default_factory=list))` — `status` ∈ `"ready" | "partial" | "gave_up" | "aborted"`; `labels` maps addon ids to preset names for messages; `notes` are things done another way (logged only).
    - Failure strings: `"repository"`, `"replace:<old id>"`, `"install:<id>"`, `"setting:<language|subtitles|kodi_settings>:<setting id>"`, `"skin:<skin id>"`, `"layout-missing:<addon id>"`, `"gave_up"`.
    - `run_preset_setup(fs: FS, paths: WizardPaths, ops: PresetOps, km: KeepMap, ui: SetupUI, now: Callable[[], str]) -> Optional[SetupResult]` — None without a marker.
    - `retry_parts(failures: List[str], preset: Preset) -> List[str]` — part keys in `part_keys(preset)` order, de-duplicated: `install:<language resource>` → `language`; `install:<skin id>` → `skin`; other `install:<id>` → `addon:<id>`; `setting:<part>:…` → `<part>`; `skin:…` → `skin`; `layout-missing:<id>` → `layout:<id>`; `replace:<old>` → `addon:<the addon whose replaces lists old>`; `repository` and `gave_up` map to nothing.
    - `restore_logins_live(ops: PresetOps, fs: FS, home: str, saved: SavedLogins, km: KeepMap) -> SavedLogins` — for each saved addon that the keepmap lists and `ops.has_addon` reports: an `xml` store goes through `ops.set_addon_setting` per listed setting (any that fails falls back to `restore_logins` for that entry); `db`/`file` stores go through `restore_logins`; returns what still waits (a `db` store that does not exist yet). Logins of addons that are not installed are dropped (the backup has them).

Phase B steps, in order; each step key is appended to `marker.done` and the marker written before the next step starts:
1. `repository` (only when `install_order(preset)` is non-empty): `ensure_repository(ops)`; False → failure `repository` (installs still try).
2. `replace:<old>` for each `replaces` id of each addon in the selection: if an installed folder's addon id matches `old` case-insensitively (`installed_addons`), `ops.set_enabled(<that id>, False)`, `fs.rmtree(<its folder>)` (stuck files → failure `replace:<old>`), then `ops.refresh_repos()`; its `addon_data` is left alone.
3. `install:<id>` for each id in `install_order(preset)`: present → enable if disabled; else `ops.install_addon(id, PRESET_INSTALL_TIMEOUT_S)`; False and `ops.aborting()` → stop with status `aborted` without marking the step; False otherwise → failure `install:<id>`.
4. `settings:language` (`locale.language` first, then the other keys), `settings:subtitles`, `settings:kodi` (the `kodi_settings` keys not starting with `lookandfeel.`): `ops.set_kodi_setting` each; refused → `setting:<part>:<id>`.
5. `skin`: `ops.set_skin(skin.id)`; False → failure `skin:<id>` and no skin settings; True → `ops.set_skin_setting` for each skin setting.
6. `settings:look`: the `lookandfeel.*` keys of `kodi_settings` (they are checked against the active skin, so they follow the switch); refused → `setting:kodi_settings:<id>`.
7. `layout:<addon id>` for each layout: addon not `has_addon` → failure `layout-missing:<id>`; else `without_logins(...)` then `ops.set_addon_setting` per setting; the ids Kodi does not keep are merged into `userdata/addon_data/<id>/settings.xml` with `merge_settings_xml` through `fs` and listed in `notes` as `"layout-file:<addon>:<setting>"`.
8. `logins` (mode `smart` only): read `keep/PRESET_LOGINS` (missing or damaged → nothing to restore); `restore_logins_live`; what waits is merged into `paths.pending_logins` (v2's later starts retry it); remove `keep/PRESET_LOGINS`.
Before step 1: count the attempt (`attempts + 1`, written before any work; `OSError` propagates). Over `MAX_ATTEMPTS` → finish with status `gave_up`, failures `["gave_up"]`, `retry = marker.parts`. Before each step: `ops.aborting()` → status `aborted`, marker kept, no record. A marker whose `preset` does not parse (`PresetError`) is cleared and gives `gave_up`.
Finish: write `InstallRecord(build_id=preset_id, name, version, kodi_min, kodi_max, addons=<installed ids>, installed_at=now(), complete=True, parts=marker.parts, failed_parts=retry_parts(failures, preset))`, merging `parts` and `addons` with the existing record when it has the same `build_id`; clear the marker; status `partial` when there are failures, else `ready`; `login_hints` = `(label, login_hint)` of each selected addon with a hint that is installed.

- [ ] **Step 1: Write the failing tests**

`tests/test_keepmap.py`:
```python
def test_without_logins_drops_keepmap_ids():
    assert without_logins("plugin.video.seren", {"trakt.auth": "T", "general.playstyle": "1"}, KM) == {"general.playstyle": "1"}

def test_credential_problems_lists_keepmap_and_suspect_settings():
    assert credential_problems("plugin.video.seren", {"trakt.auth": "T"}, KM) == ["plugin.video.seren:trakt.auth"]
    assert credential_problems("plugin.video.umbrella", {"trakt.token": "abc123", "realdebridtoken": "zz",
        "sources.timeout": "30", "auth.enabled": "true", "api_key": ""}, KM) == [
        "plugin.video.umbrella:realdebridtoken", "plugin.video.umbrella:trakt.token"]

def test_merge_settings_xml_sets_values_and_drops_default_marks():
    out = ET.fromstring(merge_settings_xml(b'<settings version="2"><setting id="a" default="true">0</setting></settings>',
                                           {"a": "1", "b": "x"}))
    assert [(s.get("id"), s.text, s.get("default")) for s in out] == [("a", "1", None), ("b", "x", None)]
```
`tests/test_presetrun.py` (`KM = load_keepmap(read(os.path.join(ROOT, "builds", "keepmap.json")))` as in `tests/test_installer.py`; `fs, paths = LocalFS(), WizardPaths.from_home(str(tmp_path))`; `p = preset_from_dict(preset_dict())`; `ALL = part_keys(p)`; `class RecordingUI(SetupUI)` storing `(code, subject)`; `marker_for(ticked, mode="on_top", **over)` = `PresetMarker(p.id, p.name, p.version, mode, [k for k in ALL if k in ticked], preset_to_dict(select_parts(p, ticked)), **over)`; `INSTALLABLE = {"resource.language.el_gr", "skin.confluence", "plugin.video.alivegr", "plugin.video.umbrella", "service.subtitles.greeksubs"}`):
```python
def test_no_marker_is_none(tmp_path):
    assert run_preset_setup(fs, paths, FakePresetOps(), KM, RecordingUI(), Clock()) is None

def test_full_run_installs_in_order_applies_settings_and_records(tmp_path):
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE)
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.install_calls == ["resource.language.el_gr", "skin.confluence", "plugin.video.alivegr",
                                 "plugin.video.umbrella", "service.subtitles.greeksubs"]
    assert [k for k, _ in ops.kodi_set][:2] == ["locale.language", "locale.country"]
    assert ops.events.index("skin:skin.confluence") < ops.events.index("set:lookandfeel.font")
    assert ops.skin_settings == [("autoscroll", True), ("homemenunoradiobutton", False)]
    assert ops.addon_settings == {("plugin.video.umbrella", "sources.timeout"): "30",
                                  ("plugin.video.umbrella", "appearance.theme"): "1"}
    assert (r.status, r.failures, r.retry) == ("ready", [], [])
    assert r.login_hints == [("Umbrella", "Open Umbrella \u2192 Settings \u2192 Accounts to sign in to Real-Debrid")]
    rec = read_record(fs, paths)
    assert (rec.build_id, rec.version, rec.complete, rec.parts, rec.failed_parts) == ("confluence-gr", "1.0.0", True, ALL, [])
    assert read_preset_marker(fs, paths) is None

def test_failed_install_is_recorded_and_the_rest_goes_on(tmp_path):
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE - {"plugin.video.umbrella"})
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert r.status == "partial" and r.failures == ["install:plugin.video.umbrella", "layout-missing:plugin.video.umbrella"]
    assert r.retry == ["addon:plugin.video.umbrella", "layout:plugin.video.umbrella"] and r.login_hints == []
    assert "service.subtitles.greeksubs" in ops.install_calls and read_record(fs, paths).failed_parts == r.retry

def test_resume_skips_done_steps(tmp_path):
    ops = FakePresetOps(present={"repository.vagval", "resource.language.el_gr", "skin.confluence"}, installable=INSTALLABLE)
    write_preset_marker(fs, paths, marker_for(ALL, done=["repository", "install:resource.language.el_gr", "install:skin.confluence"]))
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.install_calls == ["plugin.video.alivegr", "plugin.video.umbrella", "service.subtitles.greeksubs"] and ops.refreshed == 0

def test_each_step_is_saved_before_the_next_and_shutdown_keeps_the_marker(tmp_path):
    ops = FakePresetOps(present={"repository.vagval"}, installable=INSTALLABLE, abort_after_installs=2)
    write_preset_marker(fs, paths, marker_for(ALL))
    r = run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    m = read_preset_marker(fs, paths)
    assert r.status == "aborted" and m.done[-1] == "install:skin.confluence" and m.attempts == 1
    assert read_record(fs, paths) is None

def test_attempts_are_counted_and_capped(tmp_path):
    write_preset_marker(fs, paths, marker_for(ALL, attempts=3))
    r = run_preset_setup(fs, paths, FakePresetOps(), KM, RecordingUI(), Clock())
    assert (r.status, r.failures, r.retry) == ("gave_up", ["gave_up"], ALL) and read_preset_marker(fs, paths) is None

def test_replaces_remove_the_old_folder_case_insensitively_before_installing(tmp_path):  # Review Focus 1
    old = os.path.join(paths.home, "addons", "plugin.video.AliveGR")
    os.makedirs(old); open(os.path.join(old, "addon.xml"), "wb").write(b'<addon id="plugin.video.AliveGR" version="1"/>')
    ops = FakePresetOps(present={"repository.vagval", "plugin.video.AliveGR"}, installable={"plugin.video.alivegr"})
    write_preset_marker(fs, paths, marker_for({"addon:plugin.video.alivegr"}))
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert not os.path.exists(old) and ("plugin.video.AliveGR", False) in ops.enabled_calls
    assert ops.events.index("enable:plugin.video.AliveGR:False") < ops.events.index("install:plugin.video.alivegr")

def test_replaces_of_an_unticked_addon_are_left_alone(tmp_path): ...   # marker {"skin"} → AliveGR folder still there

def test_layout_never_writes_a_keepmap_login(tmp_path):
    km = load_keepmap(b'{"schema": 1, "addons": {"plugin.video.umbrella": {"store": "xml", "settings": ["trakt.token"]}}}')
    # layout {"trakt.token": "", "sources.timeout": "30"} via preset_dict(addon_layouts=...) → only sources.timeout set

def test_layout_for_an_addon_that_is_not_installed_is_skipped(tmp_path):
    # ticked {"layout:plugin.video.umbrella"}, umbrella not present → failures == ["layout-missing:plugin.video.umbrella"]

def test_layout_setting_kodi_does_not_keep_is_written_to_the_settings_file(tmp_path):
    # rejected_addon_settings={("plugin.video.umbrella", "appearance.theme")} → addon_data/plugin.video.umbrella/settings.xml
    # holds <setting id="appearance.theme">1</setting>; r.notes == ["layout-file:plugin.video.umbrella:appearance.theme"]; r.status "ready"

def test_settings_kodi_rejects_are_failures_with_their_part(tmp_path):
    # rejected_settings={"subtitles.fontsize"} → "setting:subtitles:subtitles.fontsize" in r.failures and "subtitles" in r.retry

def test_skin_switch_failure_skips_skin_settings(tmp_path):
    # skin_ok=False → "skin:skin.confluence" in r.failures, ops.skin_settings == [], "skin" in r.retry

def test_smart_reset_restores_logins_of_present_addons_through_kodi(tmp_path):
    write_json(fs, os.path.join(paths.keep, PRESET_LOGINS), {"plugin.video.seren": {"trakt.auth": "T"},
               "plugin.video.fenlight": {"rd.token": "abc"}, "plugin.video.gone": {"x": "y"}})
    ops = FakePresetOps(present={"plugin.video.seren", "plugin.video.fenlight"})
    write_preset_marker(fs, paths, marker_for({"subtitles"}, mode="smart"))
    run_preset_setup(fs, paths, ops, KM, RecordingUI(), Clock())
    assert ops.addon_settings[("plugin.video.seren", "trakt.auth")] == "T"
    assert read_json(fs, paths.pending_logins) == {"plugin.video.fenlight": {"rd.token": "abc"}}
    assert not os.path.exists(os.path.join(paths.keep, PRESET_LOGINS))

def test_on_top_has_no_logins_step(tmp_path): ...   # mode on_top → no "logins" in marker.done history, preset_logins untouched

def test_record_merges_parts_of_the_same_preset(tmp_path):
    # existing record build_id "confluence-gr", parts ["skin"], addons ["skin.confluence"]; on_top {"subtitles"}
    # → rec.parts == ["skin", "subtitles"] (part_keys order) and "skin.confluence" in rec.addons

def test_retry_parts_maps_failures():
    assert retry_parts(["install:resource.language.el_gr", "install:skin.confluence", "install:plugin.video.umbrella",
        "setting:kodi_settings:general.addonupdates", "skin:skin.confluence", "layout-missing:plugin.video.umbrella",
        "replace:plugin.video.AliveGR", "repository"], p) == [
        "addon:plugin.video.alivegr", "addon:plugin.video.umbrella", "skin", "language", "kodi_settings",
        "layout:plugin.video.umbrella"]
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_presetrun.py tests/test_keepmap.py -q`
Expected: FAIL (`run_preset_setup`, `without_logins` missing).

- [ ] **Step 3: Implement** the keepmap helpers and Phase B as in **Interfaces** (ui step `code`/`subject`: `repository`/`repository.vagval`, `replace`/old id, `install`/addon label, `settings`/part name, `skin`/skin id, `layout`/addon label, `logins`/`""`; `done`/`total` count steps of this run).

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_presetrun.py tests/test_keepmap.py tests/test_core_isolation.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/lib/vagval/core/presetrun.py matrix/plugin.program.vagval/resources/lib/vagval/core/keepmap.py tests/test_presetrun.py tests/test_keepmap.py
git commit -m "wizard: Phase B — resumable installs, settings, skin, layouts and logins from the preset marker" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: DNS check core and help text (spec §6.7)

**Files:**
- Create: `matrix/plugin.program.vagval/resources/lib/vagval/core/dns.py`, `wizard/dns-help.json`, `matrix/plugin.program.vagval/resources/dns-help.json` (byte-identical copy at creation), `tests/test_dns.py`

**Interfaces:**
- Consumes: `download.fetch_bytes`, `download.Opener`, `download.DownloadError`.
- Produces (in `vagval.core.dns`):
  - Service choice: **bash.ws** (the GR wizard's service). It returns resolver owner names, so "Your provider's DNS: Cosmote" works without an ASN table; it is HTTPS; it runs only when the user presses DNS check; the wizard sends it nothing but the lookups and two GETs. The probe sits behind `DnsProbe` so another service can replace it.
  - `BASH_WS = "https://bash.ws"`, `LOOKUPS = 10`, `HELP_PLATFORMS = ("android", "windows", "osx", "ios", "tvos", "linux", "libreelec", "coreelec", "router")`.
  - `@dataclass(frozen=True) Resolver(ip: str, owner: str, country: str = "")`; `@dataclass(frozen=True) DnsVerdict(status: str, public: Tuple[str, ...], providers: Tuple[str, ...])` (`status` ∈ `"ok" | "provider" | "unknown"`); `class DnsProbeError(Exception)`.
  - `class DnsProbe(ABC)`: attribute `service: str`; abstract `resolvers(self) -> List[Resolver]` (raises `DnsProbeError`).
  - `class BashWsProbe(DnsProbe)`: `service = "bash.ws"`; `__init__(self, opener: Opener, lookup: Callable[[str], None], lookups: int = LOOKUPS)`; `resolvers()`: `GET https://bash.ws/id` (body stripped must match `[0-9]{1,20}`, else `DnsProbeError`), then `lookup("%d.%s.bash.ws" % (i, id))` for `i` in `1..lookups` ignoring `OSError`, then `parse_bash_ws(GET https://bash.ws/dnsleak/test/<id>?json)`; any `DownloadError`/`OSError` → `DnsProbeError`.
  - `parse_bash_ws(data: bytes) -> List[Resolver]` — a JSON list; keep entries with `"type": "dns"` as `Resolver(ip, asn, country_name)`; not a JSON list → `DnsProbeError`.
  - `public_resolver_name(owner: str) -> str` — case-insensitive substring table: Cloudflare (`cloudflare`, `as13335`), Google (`google`, `as15169`), Quad9 (`quad9`, `woodynet`, `as19281`, `packet clearing house`), AdGuard (`adguard`), NextDNS (`nextdns`), OpenDNS (`opendns`, `cisco`, `as36692`), CleanBrowsing (`cleanbrowsing`), Control D (`controld`, `control d`, `windscribe`), Mullvad (`mullvad`), DNS.SB (`dns.sb`); `""` otherwise.
  - `classify(resolvers: List[Resolver]) -> DnsVerdict` — no resolvers → `unknown`; every owner public → `ok`; else `provider` with `providers` = the non-public owners (unique, first-seen order, `"?"` for an empty owner) and `public` = the public names.
  - `os_release_id(text: str) -> str` (lower-cased `ID=` value, quotes stripped, `""` when absent); `help_platform(platform: str, os_release_text: str) -> str` (`"linux"` with ID `libreelec`/`coreelec` → that id; otherwise the platform).
  - `@dataclass(frozen=True) DnsHelp(updated: str, texts: Dict[str, Dict[str, str]])`; `parse_dns_help(data: bytes) -> DnsHelp` (`{"schema": 1, "updated": "YYYY-MM-DD", "platforms": {platform: {lang: str | [lines]}}}`; a list of lines is joined with `"\n"`; raises `ValueError` when a `HELP_PLATFORMS` entry lacks `"en"`); `help_text(help: DnsHelp, platform: str, lang: str) -> str` — the platform's text in `lang` (falling back to `en`), a blank line, then the router text in the same language; an unknown platform gives the router text alone.

`wizard/dns-help.json` (write exactly this; it is the 2026 text, owner-editable on Pages):
```json
{
  "schema": 1,
  "updated": "2026-12-19",
  "platforms": {
    "android": {
      "en": ["Phone or tablet (Android 9 or newer):",
             "Settings → Network & internet → Private DNS → Private DNS provider hostname → type one.one.one.one → Save.",
             "On Samsung: Settings → Connections → More connection settings → Private DNS.",
             "",
             "Android TV / Google TV:",
             "Settings → Network & Internet → your Wi-Fi network → IP settings → Static. Keep the IP address, gateway and prefix length it shows, then set DNS 1 to 1.1.1.1 and DNS 2 to 1.0.0.1.",
             "",
             "Fire TV:",
             "Settings → Network → highlight your network → press the Menu (☰) button → Forget. Select the network again, enter the password, choose Advanced, keep the IP address, gateway and prefix length it suggests, and set DNS 1 to 1.1.1.1 and DNS 2 to 1.0.0.1."],
      "el": ["Κινητό ή tablet (Android 9 ή νεότερο):",
             "Ρυθμίσεις → Δίκτυο και διαδίκτυο → Ιδιωτικό DNS (Private DNS) → Όνομα κεντρικού υπολογιστή παρόχου ιδιωτικού DNS → γράψε one.one.one.one → Αποθήκευση.",
             "Σε Samsung: Ρυθμίσεις → Συνδέσεις → Περισσότερες ρυθμίσεις σύνδεσης → Ιδιωτικό DNS.",
             "",
             "Android TV / Google TV:",
             "Ρυθμίσεις → Δίκτυο και διαδίκτυο → το δίκτυό σου → Ρυθμίσεις IP → Στατική. Κράτα τη διεύθυνση IP, την πύλη και το μήκος προθέματος που δείχνει και βάλε DNS 1: 1.1.1.1 και DNS 2: 1.0.0.1.",
             "",
             "Fire TV:",
             "Ρυθμίσεις (Settings) → Δίκτυο (Network) → διάλεξε το δίκτυό σου → πάτα το κουμπί Μενού (☰) → Διαγραφή (Forget). Διάλεξε ξανά το δίκτυο, βάλε τον κωδικό, επίλεξε Advanced, κράτα τη διεύθυνση IP, την πύλη και το μήκος προθέματος που προτείνει και βάλε DNS 1: 1.1.1.1 και DNS 2: 1.0.0.1."]
    },
    "windows": {
      "en": ["Windows 11:",
             "Settings → Network & internet → Wi-Fi (or Ethernet) → Hardware properties → DNS server assignment → Edit → Manual → turn on IPv4 → Preferred DNS 1.1.1.1, Alternate DNS 1.0.0.1 → DNS over HTTPS: On (automatic template) → Save.",
             "",
             "Windows 10:",
             "Settings → Network & Internet → Change adapter options → right-click your connection → Properties → Internet Protocol Version 4 (TCP/IPv4) → Properties → Use the following DNS server addresses: 1.1.1.1 and 1.0.0.1 → OK."],
      "el": ["Windows 11:",
             "Ρυθμίσεις → Δίκτυο και Internet → Wi-Fi (ή Ethernet) → Ιδιότητες υλικού → Ανάθεση διακομιστή DNS → Επεξεργασία → Μη αυτόματα → ενεργοποίησε το IPv4 → Προτιμώμενο DNS 1.1.1.1, Εναλλακτικό DNS 1.0.0.1 → DNS μέσω HTTPS: Ενεργό (αυτόματο πρότυπο) → Αποθήκευση.",
             "",
             "Windows 10:",
             "Ρυθμίσεις → Δίκτυο και Internet → Αλλαγή επιλογών προσαρμογέα → δεξί κλικ στη σύνδεσή σου → Ιδιότητες → Πρωτόκολλο Internet έκδοση 4 (TCP/IPv4) → Ιδιότητες → Χρήση των παρακάτω διευθύνσεων διακομιστή DNS: 1.1.1.1 και 1.0.0.1 → OK."]
    },
    "osx": {
      "en": ["macOS (Sonoma, Sequoia, Tahoe):",
             "Apple menu → System Settings → Network → Wi-Fi (or Ethernet) → Details… next to your network → DNS → under DNS Servers press + and type 1.1.1.1, press + again and type 1.0.0.1, remove any other servers → OK."],
      "el": ["macOS (Sonoma, Sequoia, Tahoe):",
             "Μενού Apple → Ρυθμίσεις συστήματος → Δίκτυο → Wi-Fi (ή Ethernet) → Λεπτομέρειες… δίπλα στο δίκτυό σου → DNS → στους Διακομιστές DNS πάτα + και γράψε 1.1.1.1, ξανά + και γράψε 1.0.0.1, αφαίρεσε τους άλλους → OK."]
    },
    "ios": {
      "en": ["iPhone / iPad (iOS 18, iOS 26):",
             "Settings → Wi-Fi → tap ⓘ next to your network → Configure DNS → Manual → remove the listed servers → Add Server → 1.1.1.1 → Add Server → 1.0.0.1 → Save.",
             "This is per Wi-Fi network: repeat it on every network you use."],
      "el": ["iPhone / iPad (iOS 18, iOS 26):",
             "Ρυθμίσεις → Wi-Fi → πάτα ⓘ δίπλα στο δίκτυό σου → Ρύθμιση DNS → Χειροκίνητα → αφαίρεσε τους διακομιστές που υπάρχουν → Προσθήκη διακομιστή → 1.1.1.1 → Προσθήκη διακομιστή → 1.0.0.1 → Αποθήκευση.",
             "Ισχύει για κάθε δίκτυο Wi-Fi χωριστά: κάνε το σε κάθε δίκτυο που χρησιμοποιείς."]
    },
    "tvos": {
      "en": ["Apple TV (tvOS 18, tvOS 26):",
             "Settings → Network → Wi-Fi (or Ethernet) → select your network → Configure DNS → Manual → type 1.1.1.1 → Done.",
             "Apple TV takes one DNS server."],
      "el": ["Apple TV (tvOS 18, tvOS 26):",
             "Ρυθμίσεις → Δίκτυο → Wi-Fi (ή Ethernet) → διάλεξε το δίκτυό σου → Ρύθμιση DNS → Χειροκίνητα → γράψε 1.1.1.1 → Τέλος.",
             "Το Apple TV δέχεται έναν διακομιστή DNS."]
    },
    "linux": {
      "en": ["Linux (GNOME, KDE):",
             "Network settings → your connection → IPv4 → turn off automatic DNS → DNS servers: 1.1.1.1, 1.0.0.1 → Apply, then reconnect.",
             "With NetworkManager in a terminal: nmcli connection modify \"<connection name>\" ipv4.dns \"1.1.1.1 1.0.0.1\" ipv4.ignore-auto-dns yes, then reconnect."],
      "el": ["Linux (GNOME, KDE):",
             "Ρυθμίσεις δικτύου → η σύνδεσή σου → IPv4 → κλείσε το αυτόματο DNS → Διακομιστές DNS: 1.1.1.1, 1.0.0.1 → Εφαρμογή και ξανασύνδεση.",
             "Με NetworkManager σε τερματικό: nmcli connection modify \"<όνομα σύνδεσης>\" ipv4.dns \"1.1.1.1 1.0.0.1\" ipv4.ignore-auto-dns yes και ξανασύνδεση."]
    },
    "libreelec": {
      "en": ["LibreELEC:",
             "Kodi → Settings → LibreELEC → Connections → select your connection → Edit → DNS → Nameserver #1: 1.1.1.1, Nameserver #2: 1.0.0.1 → Save."],
      "el": ["LibreELEC:",
             "Kodi → Ρυθμίσεις → LibreELEC → Συνδέσεις (Connections) → διάλεξε τη σύνδεσή σου → Επεξεργασία (Edit) → DNS → Nameserver #1: 1.1.1.1, Nameserver #2: 1.0.0.1 → Αποθήκευση."]
    },
    "coreelec": {
      "en": ["CoreELEC:",
             "Kodi → Settings → CoreELEC → Connections → select your connection → Edit → DNS → Nameserver #1: 1.1.1.1, Nameserver #2: 1.0.0.1 → Save."],
      "el": ["CoreELEC:",
             "Kodi → Ρυθμίσεις → CoreELEC → Συνδέσεις (Connections) → διάλεξε τη σύνδεσή σου → Επεξεργασία (Edit) → DNS → Nameserver #1: 1.1.1.1, Nameserver #2: 1.0.0.1 → Αποθήκευση."]
    },
    "router": {
      "en": ["Or once for the whole home, on your router:",
             "Open the router's page in a browser (often http://192.168.1.1 or http://192.168.1.254; the address and password are usually on a sticker on the router), find DNS under Internet, WAN or DHCP, and set 1.1.1.1 and 1.0.0.1. Some providers' routers don't allow it; then change it on each device as above."],
      "el": ["Ή μία φορά για όλο το σπίτι, στο router:",
             "Άνοιξε τη σελίδα του router σε browser (συνήθως http://192.168.1.1 ή http://192.168.1.254· η διεύθυνση και ο κωδικός είναι συνήθως σε αυτοκόλλητο πάνω στο router), βρες το DNS στις ρυθμίσεις Internet, WAN ή DHCP και βάλε 1.1.1.1 και 1.0.0.1. Κάποια router παρόχων δεν το επιτρέπουν· τότε άλλαξέ το σε κάθε συσκευή όπως παραπάνω."]
    }
  }
}
```

- [ ] **Step 1: Write the failing tests**

`tests/test_dns.py` (`BASH = json.dumps([{"ip": "203.0.113.7", "country": "GR", "country_name": "Greece", "asn": "Cosmote", "type": "ip"}, {"ip": "162.158.1.1", "country": "DE", "country_name": "Germany", "asn": "Cloudflare, Inc.", "type": "dns"}, {"ip": "DNS is not leaking.", "country": "", "country_name": "", "asn": "", "type": "conclusion"}]).encode()`; `Serve` is a small opener test double mapping URL → bytes, raising `OSError` otherwise; `HELP = parse_dns_help(read(ROOT/"wizard/dns-help.json"))`):
```python
def test_parse_bash_ws_keeps_only_dns_rows():
    assert parse_bash_ws(BASH) == [Resolver("162.158.1.1", "Cloudflare, Inc.", "Germany")]

@pytest.mark.parametrize("data", [b"<html>", b'{"a": 1}'])
def test_parse_bash_ws_refuses_what_is_not_a_list(data):
    with pytest.raises(DnsProbeError): parse_bash_ws(data)

@pytest.mark.parametrize("owner, name", [("Cloudflare, Inc.", "Cloudflare"), ("AS13335 Cloudflare", "Cloudflare"),
    ("Google LLC", "Google"), ("WoodyNet", "Quad9"), ("AdGuard Software Ltd", "AdGuard"), ("NextDNS, Inc.", "NextDNS"),
    ("Cisco OpenDNS, LLC", "OpenDNS"), ("Cosmote", ""), ("Vodafone-panafon Hellenic Telecommunications Company SA", ""), ("", "")])
def test_public_resolver_name(owner, name):
    assert public_resolver_name(owner) == name

def test_classify_ok_when_every_resolver_is_public():
    assert classify([Resolver("1", "Cloudflare, Inc.")]) == DnsVerdict("ok", ("Cloudflare",), ())

def test_classify_provider_when_any_resolver_is_not_public():
    assert classify([Resolver("1", "Cloudflare"), Resolver("2", "Cosmote"), Resolver("3", "Cosmote")]) == DnsVerdict(
        "provider", ("Cloudflare",), ("Cosmote",))

def test_classify_unknown_without_resolvers():  # Review Focus 5
    assert classify([]).status == "unknown"

def test_probe_asks_for_an_id_looks_up_names_and_reads_the_result():
    looked = []
    probe = BashWsProbe(Serve({"https://bash.ws/id": b"8412345\n", "https://bash.ws/dnsleak/test/8412345?json": BASH}), looked.append)
    assert probe.resolvers() == [Resolver("162.158.1.1", "Cloudflare, Inc.", "Germany")]
    assert looked == ["%d.8412345.bash.ws" % i for i in range(1, 11)]

def test_probe_ignores_failed_lookups(): ...   # lookup raises socket.gaierror → same resolvers

@pytest.mark.parametrize("body", [b"", b"<html>", b"12 34", b"9" * 21])
def test_probe_refuses_an_id_that_is_not_one(body):  # Review Focus 5
    looked = []
    with pytest.raises(DnsProbeError): BashWsProbe(Serve({"https://bash.ws/id": body}), looked.append).resolvers()
    assert looked == []

def test_probe_turns_network_errors_into_probe_errors():
    with pytest.raises(DnsProbeError): BashWsProbe(Serve({}), lambda n: None).resolvers()

def test_os_release_id():
    assert os_release_id('NAME="LibreELEC"\nID=libreelec\nVERSION_ID="12.0"') == "libreelec"
    assert os_release_id('ID="coreelec"') == "coreelec" and os_release_id("") == ""

@pytest.mark.parametrize("platform, text, expected", [("linux", "ID=libreelec", "libreelec"), ("linux", "ID=coreelec", "coreelec"),
    ("linux", "ID=ubuntu", "linux"), ("android", "ID=libreelec", "android"), ("osx", "", "osx")])
def test_help_platform(platform, text, expected):
    assert help_platform(platform, text) == expected

def test_published_help_has_every_platform_in_english_and_greek():
    for platform in HELP_PLATFORMS:
        for lang in ("en", "el"):
            assert "1.1.1.1" in HELP.texts[platform][lang] or "one.one.one.one" in HELP.texts[platform][lang]

def test_help_text_adds_the_router_note_and_falls_back_to_english():
    assert help_text(HELP, "tvos", "el") == HELP.texts["tvos"]["el"] + "\n\n" + HELP.texts["router"]["el"]
    assert help_text(HELP, "tvos", "de") == help_text(HELP, "tvos", "en")
    assert help_text(HELP, "plan9", "en") == HELP.texts["router"]["en"]

def test_bundled_help_parses():
    assert parse_dns_help(read(os.path.join(ROOT, "matrix", "plugin.program.vagval", "resources", "dns-help.json"))).updated

def test_help_missing_english_is_refused():
    with pytest.raises(ValueError):
        parse_dns_help(b'{"schema": 1, "updated": "x", "platforms": {"router": {"el": "a"}}}')
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_dns.py -q`
Expected: FAIL (`vagval.core.dns` missing).

- [ ] **Step 3: Implement `dns.py`; write `wizard/dns-help.json`; copy it to `matrix/plugin.program.vagval/resources/dns-help.json`.**

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_dns.py tests/test_core_isolation.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/lib/vagval/core/dns.py wizard/dns-help.json matrix/plugin.program.vagval/resources/dns-help.json tests/test_dns.py
git commit -m "wizard: DNS check through bash.ws, public resolver classification and 2026 per-platform help (English, Greek)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: Strings in English and Greek (spec §6.3)

**Files:**
- Modify: `matrix/plugin.program.vagval/resources/language/resource.language.en_gb/strings.po`, `matrix/plugin.program.vagval/resources/lib/vagval/kodi/ui.py` (class `S`)
- Create: `matrix/plugin.program.vagval/resources/language/resource.language.el_gr/strings.po`, `tests/test_strings.py`, `tests/kodi/test_strings_ids.py`
- Test (edit): `tests/kodi/test_router.py` (reworded v2 texts)

**Interfaces:**
- Consumes: Task 2's settings.xml (labels 30001, 30006).
- Produces: `vagval.kodi.ui.S` with exactly these names and ids (screens in Tasks 12–13 use them); `strings.po` files holding exactly these ids. Remove every other id and `S` name.

| id | `S` name | English | Greek |
|---|---|---|---|
| 30000 | TITLE | VAGVAL Wizard | VAGVAL Wizard |
| 30001 | SETTINGS_CATEGORY | Advanced | Για προχωρημένους |
| 30006 | PRESETS_URL_LABEL | Preset list address | Διεύθυνση λίστας προρυθμίσεων |
| 30020 | FINISH_SETUP | Finish setup | Ολοκλήρωση ρύθμισης |
| 30025 | BACKUP_RESTORE | Backup / Restore | Αντίγραφα ασφαλείας / Επαναφορά |
| 30026 | MAINTENANCE | Maintenance | Συντήρηση |
| 30027 | ABOUT | About | Πληροφορίες |
| 30030 | UNREACHABLE | Can't reach the preset list — check your connection | Η λίστα προρυθμίσεων δεν είναι διαθέσιμη — έλεγξε τη σύνδεσή σου |
| 30031 | NO_PRESETS_FOR | No presets for Kodi {major} yet. There are presets for Kodi {majors}. | Δεν υπάρχουν ακόμη προρυθμίσεις για το Kodi {major}. Υπάρχουν για Kodi {majors}. |
| 30032 | NO_PRESETS_AT_ALL | No presets yet. | Δεν υπάρχουν ακόμη προρυθμίσεις. |
| 30034 | PRESET_GONE | That preset isn't in the list any more. | Αυτή η προρύθμιση δεν υπάρχει πια στη λίστα. |
| 30044 | NAME_VERSION | {name} v{version} | {name} v{version} |
| 30053 | REOPEN | Open Kodi again to finish. | Άνοιξε ξανά το Kodi για να ολοκληρωθεί. |
| 30056 | CHECKING | Checking… | Έλεγχος… |
| 30057 | BACKING_UP | Making a backup… | Δημιουργία αντιγράφου ασφαλείας… |
| 30058 | INSTALLING | Installing… | Εγκατάσταση… |
| 30060 | AND_MORE | …and {count} more | …και {count} ακόμη |
| 30061 | CLOSES_ITSELF | Kodi will close by itself when it finishes. | Το Kodi θα κλείσει μόνο του όταν τελειώσει. |
| 30070 | UNFINISHED_INSTALL | The last reset didn't finish. Restart Kodi — it will offer to restore your backup. | Η τελευταία επαναφορά δεν ολοκληρώθηκε. Κάνε επανεκκίνηση του Kodi — θα προτείνει επαναφορά του αντιγράφου ασφαλείας. |
| 30071 | WRONG_KODI | This preset isn't made for your Kodi version. | Αυτή η προρύθμιση δεν είναι για την έκδοση του Kodi σου. |
| 30072 | NO_SPACE | There isn't enough free space for the backup. | Δεν υπάρχει αρκετός ελεύθερος χώρος για το αντίγραφο ασφαλείας. |
| 30073 | CANCELLED | Cancelled. Nothing was changed. | Ακυρώθηκε. Δεν άλλαξε τίποτα. |
| 30081 | BACKUP_FAILED | The automatic backup couldn't be made, so nothing was changed. | Το αυτόματο αντίγραφο ασφαλείας δεν έγινε, οπότε δεν άλλαξε τίποτα. |
| 30082 | LOGINS_UNREADABLE | The logins of {addon} couldn't be read, so nothing was changed. Close {addon} and try again. | Οι συνδέσεις του {addon} δεν διαβάστηκαν, οπότε δεν άλλαξε τίποτα. Κλείσε το {addon} και δοκίμασε ξανά. |
| 30083 | LOGINS_UNREADABLE_ANY | A login store couldn't be read, so nothing was changed. Try again in a moment. | Ένα αρχείο συνδέσεων δεν διαβάστηκε, οπότε δεν άλλαξε τίποτα. Δοκίμασε ξανά σε λίγο. |
| 30084 | SAVE_FAILED | The wizard couldn't save its own data, so nothing was changed. | Ο οδηγός δεν μπόρεσε να αποθηκεύσει τα δεδομένα του, οπότε δεν άλλαξε τίποτα. |
| 30085 | APPLY_FAILED_RESTORED | The reset failed, so your previous setup was put back. Kodi will now close to finish restoring it. | Η επαναφορά απέτυχε, οπότε επανήλθε η προηγούμενη ρύθμιση. Το Kodi θα κλείσει τώρα για να ολοκληρωθεί. |
| 30086 | APPLY_FAILED_BACKUP | The reset failed and your previous setup couldn't be put back. Kodi will now close; when it starts again it will offer to restore your backup. | Η επαναφορά απέτυχε και η προηγούμενη ρύθμιση δεν επανήλθε. Το Kodi θα κλείσει τώρα· όταν ξεκινήσει θα προτείνει επαναφορά του αντιγράφου ασφαλείας. |
| 30087 | APPLY_FAILED_NO_BACKUP | The reset failed and there was no backup to put back. Kodi will now close; install a preset again once it starts. | Η επαναφορά απέτυχε και δεν υπήρχε αντίγραφο ασφαλείας. Το Kodi θα κλείσει τώρα· εγκατέστησε ξανά μια προρύθμιση όταν ξεκινήσει. |
| 30088 | INVALID_BACKUP | This backup can't be restored on this Kodi. | Αυτό το αντίγραφο ασφαλείας δεν μπορεί να επαναφερθεί σε αυτό το Kodi. |
| 30089 | RESTORE_FAILED | The backup couldn't be restored. Kodi will now close; when it starts again it will offer the backup again. | Η επαναφορά του αντιγράφου απέτυχε. Το Kodi θα κλείσει τώρα· όταν ξεκινήσει θα το προτείνει ξανά. |
| 30090 | FAILED_OTHER | It failed ({reason}). | Απέτυχε ({reason}). |
| 30091 | UNEXPECTED | Something went wrong. The details are in the Kodi log. | Κάτι πήγε στραβά. Οι λεπτομέρειες είναι στο αρχείο καταγραφής του Kodi. |
| 30100 | CLEAR_CACHE | Clear cache | Καθαρισμός cache |
| 30101 | CLEAR_PACKAGES | Clear packages | Καθαρισμός πακέτων |
| 30102 | CLEAR_THUMBNAILS | Clear thumbnails (closes Kodi) | Καθαρισμός μικρογραφιών (κλείνει το Kodi) |
| 30103 | VIEW_LOG | View the Kodi log | Προβολή αρχείου καταγραφής Kodi |
| 30104 | COPY_LOG | Copy the Kodi log | Αντιγραφή αρχείου καταγραφής Kodi |
| 30105 | FREED | Freed {mb} MB. | Ελευθερώθηκαν {mb} MB. |
| 30106 | THUMBNAILS_CLOSE | Kodi will now close so thumbnails can rebuild. | Το Kodi θα κλείσει τώρα για να ξαναφτιαχτούν οι μικρογραφίες. |
| 30107 | COPY_LOG_TO | Copy log to… | Αντιγραφή αρχείου σε… |
| 30108 | LOG_COPIED | Log copied to {folder} | Το αρχείο αντιγράφηκε στο {folder} |
| 30109 | LOG_MISSING | The Kodi log isn't there. | Το αρχείο καταγραφής του Kodi δεν υπάρχει. |
| 30110 | KODI_LOG | Kodi log | Αρχείο καταγραφής Kodi |
| 30111 | LOG_NOT_COPIED | The log couldn't be copied. | Το αρχείο δεν αντιγράφηκε. |
| 30112 | SETUP_RUNNING | Setup is already running — wait for it to finish. | Η ρύθμιση τρέχει ήδη — περίμενε να τελειώσει. |
| 30113 | NOTHING_TO_FINISH | There's nothing to finish setting up. | Δεν υπάρχει κάτι για ολοκλήρωση. |
| 30114 | FINISHING | Finishing setup… | Ολοκλήρωση ρύθμισης… |
| 30115 | BUSY | The wizard is busy — wait for it to finish. | Ο οδηγός είναι απασχολημένος — περίμενε να τελειώσει. |
| 30120 | BACKUP_NOW | Make a backup now | Δημιουργία αντιγράφου ασφαλείας τώρα |
| 30121 | BACKUP_ROW | {label} · {date} · {size} MB | {label} · {date} · {size} MB |
| 30122 | CONFIRM_RESTORE | Restore this backup? Your current setup is replaced. | Επαναφορά αυτού του αντιγράφου; Η τωρινή ρύθμιση θα αντικατασταθεί. |
| 30123 | BACKUP_SAVED | Backup saved: {name} | Το αντίγραφο αποθηκεύτηκε: {name} |
| 30124 | BACKUP_NOT_MADE | The backup couldn't be made. | Το αντίγραφο ασφαλείας δεν έγινε. |
| 30125 | BACKUP_GONE | That backup isn't there any more. | Αυτό το αντίγραφο δεν υπάρχει πια. |
| 30140 | ABOUT_WIZARD | VAGVAL Wizard v{version} | VAGVAL Wizard v{version} |
| 30141 | ABOUT_KODI | Kodi {major} ({version}) on {platform} | Kodi {major} ({version}) σε {platform} |
| 30142 | ABOUT_SOURCE | Presets and source: github.com/vagvalas/repo.vagval | Προρυθμίσεις και κώδικας: github.com/vagvalas/repo.vagval |
| 30150 | UPDATE_NOTICE | Preset {name} v{version} is out. Open the wizard to update. | Βγήκε η προρύθμιση {name} v{version}. Άνοιξε τον οδηγό για ενημέρωση. |
| 30200 | PRESETS | Presets | Προρυθμίσεις |
| 30201 | DNS_CHECK | DNS check | Έλεγχος DNS |
| 30202 | FULL_RESET | FULL reset (keeps only the repo and the wizard) | ΠΛΗΡΗΣ επαναφορά (μένουν μόνο το αποθετήριο και ο οδηγός) |
| 30203 | PRESET_UPDATE | Preset {name} has updates (v{version}) | Η προρύθμιση {name} έχει ενημέρωση (v{version}) |
| 30204 | INSTALLED_PRESET | Installed preset: {name} v{version} | Εγκατεστημένη προρύθμιση: {name} v{version} |
| 30205 | RETRY_FAILED | Retry what failed in {name} | Ξαναδοκίμασε ό,τι απέτυχε στο {name} |
| 30220 | CHECKLIST | Untick what you don't want | Ξετσέκαρε ό,τι δεν θέλεις |
| 30221 | CATEGORY_ROW | [B]{category}[/B] (whole group) | [B]{category}[/B] (όλη η ομάδα) |
| 30222 | SKIN_ROW | Skin: {name} | Κέλυφος: {name} |
| 30223 | LANGUAGE_ROW | Language: {name} | Γλώσσα: {name} |
| 30224 | SUBTITLES_ROW | Subtitles: languages and look | Υπότιτλοι: γλώσσες και εμφάνιση |
| 30225 | KODI_SETTINGS_ROW | Kodi settings ({count}) | Ρυθμίσεις Kodi ({count}) |
| 30226 | LAYOUT_ROW | Settings of {name} | Ρυθμίσεις του {name} |
| 30227 | NOTHING_TICKED | Nothing is ticked. | Δεν τσέκαρες τίποτα. |
| 30230 | CAT_LIVE | Live TV | Ζωντανή TV |
| 30231 | CAT_SERIES | Series | Σειρές |
| 30232 | CAT_MOVIES | Movies | Ταινίες |
| 30233 | CAT_SPORTS | Sports | Αθλητικά |
| 30234 | CAT_KIDS | Kids | Παιδικά |
| 30235 | CAT_SUBTITLES | Subtitles | Υπότιτλοι |
| 30236 | CAT_TOOLS | Tools | Εργαλεία |
| 30240 | MODE | How to install | Τρόπος εγκατάστασης |
| 30241 | MODE_ON_TOP | On top: keep everything, add the ticked parts | Από πάνω: μένουν όλα, προστίθενται τα τσεκαρισμένα |
| 30242 | MODE_SMART | Smart reset: start clean, keep what you didn't tick | Έξυπνη επαναφορά: καθαρή αρχή, μένει ό,τι δεν τσέκαρες |
| 30243 | CONFIRM_ON_TOP | Installs {count} addons and applies the ticked settings. Nothing is removed. Continue? | Εγκαθιστά {count} πρόσθετα και εφαρμόζει τις τσεκαρισμένες ρυθμίσεις. Δεν αφαιρείται τίποτα. Συνέχεια; |
| 30244 | CONFIRM_SMART | A backup is made first. Then {count} addons are removed: | Πρώτα γίνεται αντίγραφο ασφαλείας. Μετά αφαιρούνται {count} πρόσθετα: |
| 30245 | SMART_KEPT | Kept: your library, watched history, favourites, sources and logins, and these addons: {kept}. Continue? | Μένουν: η βιβλιοθήκη, το ιστορικό προβολής, τα αγαπημένα, οι πηγές, οι συνδέσεις και αυτά τα πρόσθετα: {kept}. Συνέχεια; |
| 30246 | SMART_KEPT_NONE | Kept: your library, watched history, favourites, sources and logins. Continue? | Μένουν: η βιβλιοθήκη, το ιστορικό προβολής, τα αγαπημένα, οι πηγές και οι συνδέσεις. Συνέχεια; |
| 30250 | STEP_REPOSITORY | Checking the VagVal repository… | Έλεγχος του αποθετηρίου VagVal… |
| 30251 | STEP_REPLACE | Removing {name}… | Αφαίρεση {name}… |
| 30252 | STEP_INSTALL | Installing {name} ({done}/{total})… | Εγκατάσταση {name} ({done}/{total})… |
| 30253 | STEP_SETTINGS | Applying Kodi settings… | Εφαρμογή ρυθμίσεων Kodi… |
| 30254 | STEP_SKIN | Switching to skin {name}… | Αλλαγή κελύφους σε {name}… |
| 30255 | STEP_LAYOUT | Applying the settings of {name}… | Εφαρμογή ρυθμίσεων του {name}… |
| 30256 | STEP_LOGINS | Restoring logins… | Επαναφορά συνδέσεων… |
| 30257 | RESETTING | Removing addons… | Αφαίρεση πρόσθετων… |
| 30260 | READY | Preset {name} v{version} is ready | Η προρύθμιση {name} v{version} είναι έτοιμη |
| 30261 | PARTIAL | Preset {name} v{version}: some parts didn't work | Προρύθμιση {name} v{version}: κάποια μέρη δεν δούλεψαν |
| 30262 | NOT_INSTALLED | Couldn't install: {names} | Δεν εγκαταστάθηκαν: {names} |
| 30263 | LAYOUT_SKIPPED | Skipped the settings of {name}: it isn't installed | Παραλείφθηκαν οι ρυθμίσεις του {name}: δεν είναι εγκατεστημένο |
| 30264 | SETTINGS_REJECTED | Settings Kodi didn't accept: {names} | Ρυθμίσεις που δεν δέχτηκε το Kodi: {names} |
| 30265 | SKIN_NOT_SET | Couldn't switch to skin {name} | Δεν έγινε αλλαγή στο κέλυφος {name} |
| 30266 | SIGN_IN | To sign in: | Για να συνδεθείς: |
| 30267 | HINT_ROW | {name}: {hint} | {name}: {hint} |
| 30268 | RETRY_NOW | Retry the parts that failed now? | Να ξαναδοκιμάσω τώρα όσα απέτυχαν; |
| 30269 | NO_REPOSITORY | The VagVal repository isn't installed. Install repository.vagval, then open the wizard again. | Το αποθετήριο VagVal δεν είναι εγκατεστημένο. Εγκατέστησε το repository.vagval και άνοιξε ξανά τον οδηγό. |
| 30270 | OFFLINE | You're offline, so addons can't be installed now. | Είσαι εκτός σύνδεσης, οπότε δεν γίνεται εγκατάσταση πρόσθετων τώρα. |
| 30271 | SETUP_GAVE_UP | Setup didn't finish after {n} tries. Open the wizard and install the preset again. | Η ρύθμιση δεν ολοκληρώθηκε μετά από {n} προσπάθειες. Άνοιξε τον οδηγό και εγκατέστησε ξανά την προρύθμιση. |
| 30272 | REPLACE_FAILED | Couldn't remove the old {names} | Δεν αφαιρέθηκε το παλιό {names} |
| 30280 | CONFIRM_FULL_RESET | FULL reset removes every addon and its data (except this wizard, the VagVal repository, certifi and this device's system addons), your favourites, sources, library and watched history, and every Kodi setting except audio, screen and the other device settings. A backup is made first. Continue? | Η ΠΛΗΡΗΣ επαναφορά αφαιρεί κάθε πρόσθετο και τα δεδομένα του (εκτός από αυτόν τον οδηγό, το αποθετήριο VagVal, το certifi και τα πρόσθετα συστήματος της συσκευής), τα αγαπημένα, τις πηγές, τη βιβλιοθήκη και το ιστορικό προβολής, και κάθε ρύθμιση του Kodi εκτός από ήχο, οθόνη και τις άλλες ρυθμίσεις της συσκευής. Πρώτα γίνεται αντίγραφο ασφαλείας. Συνέχεια; |
| 30281 | CONFIRM_FULL_RESET_AGAIN | Are you sure? Only Backup / Restore can bring it back. | Είσαι σίγουρος; Μόνο η Επαναφορά αντιγράφου μπορεί να τα φέρει πίσω. |
| 30290 | DNS_CHECKING | Checking your DNS with bash.ws… | Έλεγχος του DNS σου μέσω bash.ws… |
| 30291 | DNS_OK | OK: your DNS is {names}. | Εντάξει: το DNS σου είναι {names}. |
| 30292 | DNS_PROVIDER | You use your provider's DNS ({names}). Switch to Cloudflare 1.1.1.1 or another public DNS. How to on {platform}: | Χρησιμοποιείς το DNS του παρόχου σου ({names}). Άλλαξέ το σε Cloudflare 1.1.1.1 ή άλλο δημόσιο DNS. Πώς γίνεται σε {platform}: |
| 30293 | DNS_FAILED | The DNS check couldn't run (bash.ws didn't answer). How to set Cloudflare 1.1.1.1 on {platform}: | Ο έλεγχος DNS δεν έγινε (το bash.ws δεν απάντησε). Πώς βάζεις Cloudflare 1.1.1.1 σε {platform}: |
| 30294 | DNS_AGAIN | Check again? | Νέος έλεγχος; |

The Greek file uses the same header as the English one with `Language-Team: Greek (Greece)` and `Language: el_GR`; each entry has `msgid` = the English text and `msgstr` = the Greek text.

- [ ] **Step 1: Write the failing tests**

`tests/test_strings.py` (pure: parse both `.po` files into `{id: (msgid, msgstr)}`):
```python
def test_greek_has_every_english_string():
    assert set(po(EL)) == set(po(EN))

def test_every_greek_string_is_translated_and_matches_its_english_msgid():
    for sid, (msgid, msgstr) in po(EL).items():
        assert msgstr.strip() and msgid == po(EN)[sid][0], sid

def test_greek_keeps_the_fields_of_each_string():
    for sid, (msgid, msgstr) in po(EL).items():
        assert sorted(re.findall(r"{(\w+)}", msgid)) == sorted(re.findall(r"{(\w+)}", msgstr)), sid

def test_settings_xml_has_only_the_preset_list_address():
    settings = ET.parse(SETTINGS_XML).getroot()
    assert [s.get("id") for s in settings.iter("setting")] == ["presets_url"]
    assert settings.find(".//setting/default").text == "https://vagval.com/repo.vagval/presets/presets.json"
```
`tests/kodi/test_strings_ids.py`:
```python
def test_every_s_id_is_in_strings_po():
    ids = {v for k, v in vars(S).items() if k.isupper()}
    assert ids == set(po(EN)) and S.FULL_RESET == 30202 and S.DNS_AGAIN == 30294
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_strings.py tests/kodi/test_strings_ids.py -q`
Expected: FAIL (no Greek file; ids differ).

- [ ] **Step 3: Write both `.po` files and `S` from the table; update reworded v2 texts in existing router tests** (e.g. `"Finish setup"`, the UNFINISHED and KEEP_LOGINS texts).

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_strings.py tests/kodi -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/language matrix/plugin.program.vagval/resources/lib/vagval/kodi/ui.py tests/test_strings.py tests/kodi/test_strings_ids.py tests/kodi/test_router.py
git commit -m "wizard: English and Greek strings for presets, resets and the DNS check" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: Screens — Home, Presets, Checklist, Mode, Progress and Result (spec §6.3 items 1–5)

**Files:**
- Modify: `matrix/plugin.program.vagval/resources/lib/vagval/kodi/router.py`, `matrix/plugin.program.vagval/resources/lib/vagval/kodi/ui.py`, `tests/fakes/xbmcgui.py`, `tests/fakes/fakestate.py`, `tests/kodi/conftest.py` (receives the `wizard` fixture), `tests/kodi/test_router.py` (loses it)
- Create: `tests/kodi/test_router_presets.py`

**Interfaces:**
- Consumes: `presets.*` (Task 3), `remote.load_document` (Task 4), `record.read_record/read_preset_marker` (Task 5), `reset.installed_addons/smart_keep/keep_choice_for/smart_preview` (Task 6), `installer.start_preset/PRESET_MODES` (Task 7), `presetrun.run_preset_setup/SetupUI/SetupResult/REPOSITORY_ID` (Tasks 8–9), `S` (Task 11).
- Produces:
  - `ui.BUNDLED_PRESETS = <resources>/presets.json`; `ui.presets_url() -> str` (setting `presets_url`, else `PRESETS_URL`); `ui.load_presets(opener: Opener) -> Tuple[List[Preset], str, str]` = `(presets, message, fetch_error)` via `load_document(KodiFS(), fetch, parse_presets-first-element, paths.cache/presets.json, BUNDLED_PRESETS)`; `message` is `text(S.UNREACHABLE)` when nothing loaded, else `""`; problems are logged at LOGWARNING.
  - `ui.load_keepmap(opener)` keeps its signature, now through `load_document` with cache `keepmap.json` and the bundled keepmap.
  - `ui.category_label(category: str) -> str` (the `S.CAT_*` text for a known category, else `category.capitalize()`); `ui.checklist_labels(rows: List[ChecklistRow]) -> List[str]` (category rows `S.CATEGORY_ROW`, addon rows `"    " + subject`, skin `S.SKIN_ROW` with `name = id[len("skin."):].capitalize()`, language `S.LANGUAGE_ROW` with `name = value[len("resource.language."):]`, subtitles `S.SUBTITLES_ROW`, kodi_settings `S.KODI_SETTINGS_ROW` with `count`, layout `S.LAYOUT_ROW`).
  - `ui.ProgressSetupUI(SetupUI)` over a `DialogProgress` and `ui.BackgroundSetupUI(SetupUI)` over a `DialogProgressBG` — `step` maps codes to `S.STEP_*`, percent `done * 100 // total`, and swallows `RuntimeError` (a dialog Kodi closed during a skin reload). `ui._STAGE_TEXT` gains `"reset": S.RESETTING`.
  - `ui.show_setup_result(result: SetupResult) -> bool` — the dialog heading is `S.READY`/`S.PARTIAL` with `name`/`version` (for `gave_up`: heading `S.TITLE`, message `S.SETUP_GAVE_UP` with `n=3`); message lines: `S.NOT_INSTALLED` (labels joined by ", "), one `S.LAYOUT_SKIPPED` per missing layout, `S.SETTINGS_REJECTED` (ids), `S.SKIN_NOT_SET`, `S.REPLACE_FAILED`, then `S.SIGN_IN` and one `S.HINT_ROW` per hint; with a non-empty `retry` it asks `yesno(lines + S.RETRY_NOW)` and returns the answer, else `ok` and False. `notes` and failures go to the log.
  - Router: `_SCREENS = {"home", "presets", "backups", "maintenance", "about"}`; actions add `"preset"` (param `id`), `"retry"`. Home order: `S.FINISH_SETUP` (when `setup_unfinished`), `S.INSTALLED_PRESET` (when a record exists), `S.PRESET_UPDATE` (folder=False, action `preset`, `id`), `S.RETRY_FAILED` (when `record.failed_parts`), `S.PRESETS` (folder), `S.DNS_CHECK`, `S.BACKUP_RESTORE` (folder), `S.MAINTENANCE` (folder), `S.ABOUT` (folder), `SEPARATOR = "\u2014" * 12` (noop), `"[COLOR red]" + text(S.FULL_RESET) + "[/COLOR]"` (action `full_reset`, wired in Task 13).
  - Preset flow (`_preset(params)` under `_while_holding(HOLDER_INSTALL, …)`): load presets → `find_preset` (else `S.PRESET_GONE`) → range (else `S.WRONG_KODI`) → `Dialog().multiselect(text(S.CHECKLIST), checklist_labels(rows), preselect=list(range(len(rows))))` (None → stop; empty tick set → `ok(S.NOTHING_TICKED)`) → `Dialog().select(text(S.MODE), [S.MODE_ON_TOP, S.MODE_SMART])` (−1 → stop) → if any `addon:`/`skin`/`language` part is ticked: `fetch_error == "network"` → `ok(S.OFFLINE)`; `not ops.has_addon(REPOSITORY_ID)` → `ok(S.NO_REPOSITORY)` → question: On top `S.CONFIRM_ON_TOP(count=<ticked addon rows + skin + language resource>)`; Smart `with_detail(S.CONFIRM_SMART(count), removed ids)` + `CR` + `S.SMART_KEPT(kept=", ".join(kept))` or `S.SMART_KEPT_NONE`, then `with_closing_note` → `with_progress(start_preset(make_install_env(progress, opener, km), preset, ticked, mode, ops.current_skin()))` → Smart: `ui.show_outcome(outcome)` (Kodi closes); On top ok: `_run_setup(ops, km, ProgressSetupUI)` then `show_setup_result` and, when it returns True, `_retry_now(preset id)`.
  - `_retry_now(preset_id)` / action `retry`: record's `failed_parts ∩ part_keys(catalog preset)` → `start_preset(..., mode="on_top")` → Phase B → result dialog.
  - Fakes: `Dialog.multiselect(heading, options, autoclose=0, preselect=None, useDetails=False)` records `{"kind": "multiselect", "options", "preselect"}` and returns `STATE.multiselect_answer` (default `"preselect"` meaning: return `preselect`); `Dialog.select(heading, list, ...)` records and pops `STATE.select_answers` (default `-1`); `xbmcgui.DialogProgressBG` (`create`, `update`, `close`, `isFinished`) recording into `STATE.progress_bg`.

- [ ] **Step 1: Write the failing tests**

`tests/kodi/test_router_presets.py` (first move the autouse `wizard` fixture of `tests/kodi/test_router.py` — fake opener, recorded `force_close` — into `tests/kodi/conftest.py` so every router test file gets it; fixture: `STATE.opener.serve(PRESETS_URL, doc(preset_dict()))`; `fakes.installed["repository.vagval"] = True`; `fakes.skin = "skin.confluence"`; `fakes.kodi_settings` holds every Kodi setting id in `preset_dict()` with a matching type (`subtitles.languages` a list, `subtitles.fontsize` an int, the rest strings); `make_reset_home(Path(fakes.root))`; `paths = lambda: ui.wizard_paths()`; `ITEMS = lambda: route([BASE, "1", ""]) or fakes.items`):
```python
def test_home_lists_presets_dns_backup_maintenance_about_then_full_reset_last(fakes):
    items = ITEMS()
    assert items[:5] == ["Presets", "DNS check", "Backup / Restore", "Maintenance", "About"]
    assert items[-2:] == ["\u2014" * 12, "[COLOR red]FULL reset (keeps only the repo and the wizard)[/COLOR]"]

def test_home_shows_the_installed_preset_and_its_update(fakes):
    # write_record(build_id "confluence-gr", name "Confluence GR", version "1.0.0"); catalog serves version "1.0.1"
    assert ITEMS()[:2] == ["Installed preset: Confluence GR v1.0.0", "Preset Confluence GR has updates (v1.0.1)"]
    assert "action=preset" in fakes.listing[1]["url"] and "id=confluence-gr" in fakes.listing[1]["url"]

def test_home_offers_retry_when_parts_failed(fakes):
    # record failed_parts ["addon:plugin.video.umbrella"] → "Retry what failed in Confluence GR" with action=retry

def test_presets_screen_lists_presets_for_this_kodi(fakes):
    route([BASE, "1", "?action=presets"])
    assert fakes.items == ["Confluence GR v1.0.0"] and fakes.listing[0]["plot"] == "Confluence, Greek subtitles, Umbrella"

def test_presets_screen_names_the_kodi_versions_that_have_presets(fakes):
    fakes.kodi_version("20.2.0"); route([BASE, "1", "?action=presets"])
    assert fakes.items == ["No presets for Kodi 20 yet. There are presets for Kodi 21."]

def test_presets_screen_unreachable_without_cache_or_bundle(fakes, monkeypatch):
    # opener has no route; monkeypatch ui.BUNDLED_PRESETS to a missing path → items == [UNREACHABLE text]

def test_presets_screen_uses_the_bundled_list_when_pages_has_none_yet(fakes, monkeypatch, tmp_path):
    # PRESETS_URL served with status 404; ui.BUNDLED_PRESETS → tmp file holding doc(preset_dict()) → "Confluence GR v1.0.0"

def test_checklist_starts_all_ticked_with_category_rows(fakes):
    fakes.multiselect_answer = None
    route([BASE, "-1", "?action=preset&id=confluence-gr"])
    d = [x for x in fakes.dialogs if x["kind"] == "multiselect"][0]
    assert d["options"] == ["[B]Live TV[/B] (whole group)", "    AliveGR", "[B]Movies[/B] (whole group)", "    Umbrella",
        "[B]Subtitles[/B] (whole group)", "    GreekSubs", "Skin: Confluence", "Language: el_gr",
        "Subtitles: languages and look", "Kodi settings (2)", "Settings of Umbrella"]
    assert d["preselect"] == list(range(11)) and not os.path.exists(paths().preset_marker)

def test_nothing_ticked_says_so(fakes):
    fakes.multiselect_answer = []; route([BASE, "-1", "?action=preset&id=confluence-gr"])
    assert fakes.dialogs[-1]["message"] == "Nothing is ticked."

def test_on_top_subtitles_only_applies_only_subtitle_settings(fakes):
    fakes.multiselect_answer = [8]; fakes.select_answers = [0]; fakes.yesno_answers([True])
    route([BASE, "-1", "?action=preset&id=confluence-gr"])
    set_ids = [r["params"]["setting"] for r in fakes.jsonrpc if r["method"] == "Settings.SetSettingValue"]
    assert set_ids == ["subtitles.languages", "subtitles.fontsize", "subtitles.colorpick", "subtitles.tv", "locale.subtitlelanguage"]
    assert not [b for b in fakes.builtins if b.startswith("InstallAddon(")] and not fakes.force_closed
    assert fakes.dialogs[-1]["heading"] == "Preset Confluence GR v1.0.0 is ready"

def test_smart_reset_question_names_what_goes_and_what_stays(fakes):
    fakes.multiselect_answer = [0, 2, 3, 4, 5, 6, 7, 8, 9, 10]  # every row but AliveGR's
    fakes.select_answers = [1]; fakes.yesno_answers([False])
    route([BASE, "-1", "?action=preset&id=confluence-gr"])
    msg = fakes.dialogs[-1]["message"]
    assert "Then 7 addons are removed:" in msg and "plugin.video.umbrella" in msg
    assert "these addons: plugin.video.alivegr, resource.images.alivegr.artwork, script.module.six, script.module.tulip" in msg
    assert msg.endswith("Kodi will close by itself when it finishes.")
    assert os.path.isdir(os.path.join(fakes.home, "addons", "plugin.video.umbrella"))

def test_smart_reset_closes_kodi_after_phase_a(fakes):
    # same ticks, yes → fakes.force_closed; read_preset_marker(...).applied_at != ""; an auto-*.zip in paths().backups

def test_without_the_repository_installs_are_refused(fakes):
    # del fakes.installed["repository.vagval"]; tick an addon row; select 0 → message == NO_REPOSITORY text; no marker

def test_offline_installs_are_refused(fakes):
    # opener.fail(PRESETS_URL); cache file holds the catalog; tick an addon → message == OFFLINE text

def test_failed_parts_are_offered_again_and_retried(fakes):
    # multiselect_answer [2, 3] (Movies header + Umbrella row), select_answers [0] (On top);
    # no after_builtin rule for umbrella (its install times out, in virtual time);
    # yesno answers [True (confirm), True (retry), False (second retry question)] →
    # fakes.builtins.count("InstallAddon(plugin.video.umbrella)") == 2

def test_a_second_install_waits_for_the_first(fakes):
    # fakes.window_props[(10000, "vagval.firstrun")] = "install" → dialogs[-1] message == BUSY text
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/kodi/test_router_presets.py -q`
Expected: FAIL (no `presets` screen, no `preset` action).

- [ ] **Step 3: Implement** the ui helpers, the fakes and the router flows as in **Interfaces**.

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/kodi -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/lib/vagval/kodi tests/fakes tests/kodi
git commit -m "wizard: Home, Presets, checklist, mode question, progress and result screens" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 13: Screens — FULL reset, DNS check, Finish setup and the startup service

**Files:**
- Modify: `matrix/plugin.program.vagval/resources/lib/vagval/kodi/router.py`, `matrix/plugin.program.vagval/resources/lib/vagval/kodi/ui.py`, `matrix/plugin.program.vagval/resources/lib/vagval/kodi/env.py`, `tests/fakes/xbmc.py`
- Create: `tests/kodi/test_router_reset_dns.py`
- Test: `tests/kodi/test_strings_ids.py` (add the unused-string check)

**Interfaces:**
- Consumes: `installer.full_reset`, `dns.*` (Task 10), `presetrun.run_preset_setup`, `presets.find_update`, `presets_for_kodi`, `firstrun.run_first_start`.
- Produces:
  - `env.lookup_host(name: str) -> None` (`socket.gethostbyname(name)`), `env.read_os_release() -> str` (`KodiFS().read_bytes("/etc/os-release")` decoded, `""` on `OSError`), `env.ui_language() -> str` (`xbmc.getLanguage(xbmc.ISO_639_1)` lower-cased, `"en"` when empty).
  - `ui.BUNDLED_DNS_HELP = <resources>/dns-help.json`; `ui.load_dns_help(opener) -> DnsHelp` (cache `dns-help.json`, bundled fallback; the bundled copy always parses).
  - Router `_PLATFORM_NAMES` adds `"libreelec": "LibreELEC"`, `"coreelec": "CoreELEC"`, and uses `"Apple TV"` for tvos and `"iPhone / iPad"` for ios in DNS texts.
  - Action `full_reset`: `yesno(with_closing_note(S.CONFIRM_FULL_RESET))` → `yesno(S.CONFIRM_FULL_RESET_AGAIN)` → under `HOLDER_INSTALL`: `with_progress(full_reset(make_install_env(progress)))` → `show_outcome` (Kodi closes when it went through).
  - Action `dns`: loop { `DialogProgress` with `S.DNS_CHECKING` while `BashWsProbe(make_kodi_opener(), env.lookup_host).resolvers()` runs; `DnsProbeError` → status `unknown` }; `ok` → `ok(S.DNS_OK(names=", ".join(public)))` and stop; `provider` → heading `S.DNS_CHECK`, text `S.DNS_PROVIDER(names, platform)` + `"\n\n"` + `help_text(load_dns_help(...), help_platform(detect_platform(), read_os_release() if linux else ""), ui_language())` in a `textviewer`; `unknown` → the same with `S.DNS_FAILED`; then `yesno(S.DNS_AGAIN)` → True repeats the loop.
  - `_finish_setup_now`: when `paths.preset_marker` exists, run Phase B with `ProgressSetupUI` and `show_setup_result`; otherwise v2's `retry_setup`.
  - Service: `_setup_work` also counts `paths.preset_marker`; `_first_start` runs `run_first_start(...)` and then, unless it returned status `"interrupted"`, `run_preset_setup(fs, paths, KodiPlatformOps(), km, BackgroundSetupUI(), ui.now_text)` and `show_setup_result` on a result (a retry answer starts `_retry_now`); `_update_check` (once a day, `state.json` `last_update_check` as v2): `find_update(presets_for_kodi(load_presets(...)[0], kodi_version()), record.build_id, record.version)` → `notify(S.UPDATE_NOTICE(name, version))`.
  - Fake `xbmc.getLanguage` already exists (Task 8).

- [ ] **Step 1: Write the failing tests**

`tests/kodi/test_router_reset_dns.py` (`BASH_ID = "https://bash.ws/id"`, `BASH_JSON = "https://bash.ws/dnsleak/test/8412345?json"`; `monkeypatch.setattr(env, "lookup_host", lambda n: None)` in a fixture; `rows(owner)` builds bash.ws JSON with one `dns` row):
```python
def test_full_reset_asks_twice_and_names_what_goes(fakes):
    fakes.yesno_answers([True, False]); route([BASE, "-1", "?action=full_reset"])
    q = [d["message"] for d in fakes.dialogs if d["kind"] == "yesno"]
    assert q[0].startswith("FULL reset removes every addon and its data") and q[0].endswith("when it finishes.")
    assert q[1] == "Are you sure? Only Backup / Restore can bring it back."
    assert os.path.isdir(os.path.join(fakes.home, "addons", "plugin.video.umbrella"))

def test_full_reset_after_two_yeses_backs_up_wipes_and_closes(fakes):
    fakes.yesno_answers([True, True]); route([BASE, "-1", "?action=full_reset"])
    assert fakes.force_closed and sorted(os.listdir(os.path.join(fakes.home, "addons"))) == [
        "broken.addon", "inputstream.adaptive", "plugin.program.vagval", "repository.vagval", "script.module.certifi"]

def test_dns_check_ok(fakes):
    fakes.opener.serve(BASH_ID, b"8412345"); fakes.opener.serve(BASH_JSON, rows("Cloudflare, Inc."))
    route([BASE, "-1", "?action=dns"])
    assert fakes.dialogs[-1]["message"] == "OK: your DNS is Cloudflare."

def test_dns_check_provider_shows_platform_help(fakes, fake_conditions):
    fake_conditions({"System.Platform.OSX"}); fakes.yesno_answer = False
    fakes.opener.serve(BASH_ID, b"8412345"); fakes.opener.serve(BASH_JSON, rows("Cosmote"))
    route([BASE, "-1", "?action=dns"])
    tv = [d for d in fakes.dialogs if d["kind"] == "textviewer"][0]["message"]
    assert tv.startswith("You use your provider's DNS (Cosmote). Switch to Cloudflare 1.1.1.1 or another public DNS. How to on macOS:")
    assert "System Settings → Network" in tv and "Or once for the whole home, on your router:" in tv

def test_dns_help_in_greek(fakes, fake_conditions):
    fakes.language = "el"; ...   # same as above → "Ρυθμίσεις συστήματος → Δίκτυο" in the textviewer text

def test_dns_check_again_runs_the_probe_again(fakes):
    fakes.yesno_answers([True, False]); ...   # provider rows → fakes.opener.requests.count(BASH_ID) == 2

def test_dns_check_when_bash_ws_is_down_still_shows_help(fakes, fake_conditions):  # Review Focus 5
    fake_conditions({"System.Platform.Windows"}); fakes.yesno_answer = False
    route([BASE, "-1", "?action=dns"])
    tv = [d for d in fakes.dialogs if d["kind"] == "textviewer"][0]["message"]
    assert tv.startswith("The DNS check couldn't run (bash.ws didn't answer). How to set Cloudflare 1.1.1.1 on Windows:")
    assert "DNS server assignment" in tv

def test_dns_help_on_libreelec(fakes, fake_conditions, monkeypatch):
    fake_conditions({"System.Platform.Linux"}); monkeypatch.setattr(env, "read_os_release", lambda: "ID=libreelec")
    # bash.ws down → "on LibreELEC:" and "Kodi → Settings → LibreELEC → Connections" in the text

def test_service_runs_phase_b_after_a_smart_reset(fakes):
    # marker mode "smart", applied_at "S", parts ["subtitles"]; service_main() →
    # subtitle Settings.SetSettingValue calls made; read_record(...).build_id == "confluence-gr"; no marker; fakes.progress_bg non-empty

def test_service_offers_the_backup_when_the_reset_was_interrupted(fakes):
    # applying.json naming an existing backup + marker applied_at "" ; yesno answer False →
    # marker removed and no Settings.SetSettingValue sent

def test_service_update_notice_names_the_new_preset_version(fakes):
    # record 1.0.0, catalog 1.0.1 → notification message "Preset Confluence GR v1.0.1 is out. Open the wizard to update."

def test_finish_setup_runs_a_waiting_preset_marker(fakes):
    # marker on_top {"subtitles"}; route ?action=maint&op=finish_setup → subtitle settings set; marker gone
```
`tests/kodi/test_strings_ids.py` add:
```python
def test_every_string_is_used():
    code = "".join(open(p, encoding="utf-8").read() for p in glob(os.path.join(KODI_DIR, "*.py")))
    used = {v for k, v in vars(S).items() if k.isupper() and ("S." + k) in code} | {30001, 30006}
    assert used == set(po(EN))
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/kodi/test_router_reset_dns.py tests/kodi/test_strings_ids.py -q`
Expected: FAIL (no `full_reset`/`dns` actions).

- [ ] **Step 3: Implement** the env helpers, the loaders and the router actions and service as in **Interfaces**.

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest -q -p no:cacheprovider`
Expected: the whole suite PASS.

- [ ] **Step 5: Commit**

```bash
git add matrix/plugin.program.vagval/resources/lib/vagval/kodi tests/fakes tests/kodi/test_router_reset_dns.py tests/kodi/test_strings_ids.py
git commit -m "wizard: FULL reset with double confirmation, DNS check with platform help, preset setup at Kodi start" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 14: The preset maker (spec §6.5)

**Files:**
- Create: `tools/presetlib/__init__.py`, `tools/presetlib/indexes.py`, `tools/make_preset.py`, `tests/test_presetlib.py`, `tests/test_make_preset.py`

**Interfaces:**
- Consumes: `hublib.config.load_config/hub_dirs/Config/Tier`, `hublib.feeds.parse_index/Net/FeedError`, `hublib.index.read_index`, `hublib.kodiversion.overlap`; `vagval.core.reset.installed_addons`, `vagval.core.overlay.extract_overlay`, `vagval.core.rules.is_excluded_setting`, `vagval.core.keepmap.load_keepmap/without_logins/credential_problems`, `vagval.core.presets.*`, `vagval.core.versions.kodi_range_for_major/compare_versions`, `vagval.core.fs.LocalFS`.
- Produces:
  - `presetlib.indexes`: `@dataclass(frozen=True) Available(tier: str, sources: Dict[str, str], official_checked: bool)` (`sources`: addon id → `"builtin"`, `"hub:<dir>"`, `"vagval:repo"`, `"vagval:matrix"`, `"official"`); `tiers_for_range(config: Config, kodi_min: str, kodi_max: str) -> List[Tier]` (tiers whose range overlaps); `available_ids(repo_root: str, config: Config, tier: Tier, net: Any, offline: bool = False) -> Available` (union of `config.builtin`, every hub dir of that tier read with `read_index(<root>/hub, name)`, `repo/zips/addons.xml`, `matrix/zips/addons.xml`, and — unless `offline` — `parse_index(net.fetch(tier.official))`; a `FeedError` propagates); `near_miss(available: Available, addon_id: str) -> str` (an id equal ignoring case, else `""`).
  - `tools/make_preset.py` (adds `matrix/plugin.program.vagval/resources/lib` to `sys.path` like v2's `make_build.py` did; Python 3.8):
    `python tools/make_preset.py --profile "<Kodi home>" --preset <id> --name "…" --kodi {20,21,22} [--description "…"] [--layouts a,b] [--write] [--offline] [--repo-root .]` with derived defaults `--presets <root>/presets/presets.json`, `--categories <root>/presets/categories.json`, `--keepmap <root>/builds/keepmap.json`, `--sources <root>/hub/sources.json`.
    Exit codes `EXIT_OK = 0`, `EXIT_CREDENTIALS = 2`, `EXIT_PROBLEM = 3` (a bad option, an unreadable profile/keepmap/categories, uncategorised addons, a `--layouts` addon that is not installed; argparse errors also give 3).
    Functions: `main(argv: Optional[List[str]] = None, net: Optional[Any] = None) -> int` (`net` defaults to `hublib.feeds.Net()`, made only when the official index is needed); `top_level_addons(installed: Dict[str, AddonInfo], builtin: FrozenSet[str]) -> List[str]` (installed ids that no installed addon requires, minus `skin.*`, `resource.language.*`, `repository.*`, the wizard, `script.module.certifi`, binary and unreadable addons, and builtin ids; sorted); `read_skin_settings(data: bytes) -> Dict[str, Union[str, bool]]` (`type="bool"` → JSON bool, everything else text); `read_addon_settings(data: bytes) -> Dict[str, str]` (v2 format: settings without `default="true"`; v1 `value=` format: every setting); `split_guisettings(data: bytes) -> Tuple[str, Dict[str, str], Dict[str, str], Dict[str, str]]` = `(skin id, language, subtitles, kodi_settings)`: language = non-default `locale.*` except `locale.subtitlelanguage`, plus the current `locale.language` when any other `locale.*` is non-default; subtitles = non-default `subtitles.*` and `locale.subtitlelanguage`; kodi_settings = `extract_overlay(data)` minus `locale.*`, `subtitles.*`, `lookandfeel.skin`; everything matching `is_excluded_setting` dropped; skin id = `lookandfeel.skin` (default `skin.estuary`); `bump_version(version: str) -> str` (last number + 1: `"1.0.3"` → `"1.0.4"`); `merge_into(doc: Optional[bytes], preset: Preset) -> Tuple[bytes, str, bool]` = `(new document, version written, changed)` — same id: replace in place, bump the version only when anything other than the version differs; new id: append with `"1.0.0"`.
    Behaviour: read the profile → tier via `tiers_for_range(config, *kodi_range_for_major(kodi))` (exactly one tier expected for one major) → keep top-level addons served for that tier (`--offline`: also keep ids found nowhere locally, printed as "unverified until CI checks Kodi's repo") → print `Not served by the Hub, our tiers or Kodi's repo for Kodi <n>: <ids>` and, for a case-only difference, `<id>: did you mean <near miss>?` → categories from `categories.json`; uncategorised → print `No category for: <ids> — add them to presets/categories.json`, exit 3 (no write) → addons sorted by the categories list order, then id → skin settings from `addon_data/<skin>/settings.xml` and each `--layouts` addon's `addon_data/<id>/settings.xml` pass through `without_logins`; any `credential_problems` left (skin or layouts) → print `Settings that look like logins: <addon:setting …>` (never values) and exit 2 → print `json.dumps(preset_to_dict(preset), indent=2, ensure_ascii=False)` between `--- preset ---` and `--- end ---` lines, plus counts of dropped login and device settings → with `--write`: `merge_into` and write `presets/presets.json`, print `Wrote <id> v<version> to <path>` or `No changes; <id> stays v<version>`.
  - `presets/categories.json` format (validated by Task 15; seeded in Task 16): `{"schema": 1, "categories": [ordered ids], "addons": {addon id: category}}`.

- [ ] **Step 1: Write the failing tests**

Test scaffolding in each file: `import hub_fakes  # noqa: F401  (puts tools/ on sys.path)`; a `repo_root` fixture writing `hub/sources.json` (tiers nexus/omega/piers with official URLs `https://mirrors.example/<tier>/addons.xml.gz`, one source `umbrella` with dir `omega` and one `twilight0` with dir `main`, `builtin: ["skin.estuary", "resource.language.en_gb", "inputstream.adaptive"]`), `hub/umbrella-omega-omega/addons.xml` (umbrella), `hub/twilight0-main-omega/addons.xml` (alivegr, subtitles.gr), `repo/zips/addons.xml` (repository.vagval), `matrix/zips/addons.xml` (plugin.video.seren, plugin.program.vagval), `presets/categories.json` (`live`: alivegr; `movies`: umbrella, seren; `subtitles`: service.subtitles.subtitles.gr, service.subtitles.greeksubs), `builds/keepmap.json` (a copy of the real one plus `plugin.video.umbrella` xml store with `trakt.token`); `NET = FakeNet({"https://mirrors.example/omega/addons.xml.gz": gzip.compress(index_xml(addon_xml("skin.confluence", "5.0"), addon_xml("resource.language.el_gr", "11.0"), addon_xml("service.subtitles.greeksubs", "1.0")))})`; a `profile` fixture with addons (folder → requires): `plugin.video.umbrella` → `script.module.requests`; `plugin.video.alivegr` → `script.module.tulip`; `plugin.video.seren` → `context.seren`; `context.seren`; `script.module.requests`; `script.module.tulip`; `plugin.video.thecrew`; `service.subtitles.greeksubs`; `skin.confluence`; `resource.language.el_gr`; `repository.umbrella`; `plugin.program.vagval`; `inputstream.adaptive` (dll); `guisettings.xml` (`lookandfeel.skin` skin.confluence, `locale.language` default en_gb, `subtitles.languages` English,Greek, `subtitles.fontsize` 44, `subtitles.custompath` /Users/x, `general.addonupdates` 2, `audiooutput.audiodevice` X, `services.webserver` true); `addon_data/skin.confluence/settings.xml` (`autoscroll` bool true, `homepath` string "x"); `addon_data/plugin.video.umbrella/settings.xml` (v2 format: `sources.timeout` 30, `trakt.token` (non-default) abc, `appearance.theme` default="true" 0).

`tests/test_presetlib.py`:
```python
def test_tiers_for_range(repo_root):
    cfg = load_config(os.path.join(repo_root, "hub", "sources.json"))
    assert [t.name for t in tiers_for_range(cfg, "21.0.0", "21.89.99")] == ["omega"]
    assert [t.name for t in tiers_for_range(cfg, "21.90.0", "22.89.99")] == ["piers"]
    assert [t.name for t in tiers_for_range(cfg, "20.0.0", "21.89.99")] == ["nexus", "omega"]

def test_available_ids_union_of_builtin_hub_ours_and_official(repo_root):
    a = available_ids(repo_root, cfg, omega, NET)
    assert a.sources["plugin.video.umbrella"] == "hub:umbrella-omega-omega" and a.sources["plugin.video.seren"] == "vagval:matrix"
    assert a.sources["skin.confluence"] == "official" and a.sources["skin.estuary"] == "builtin" and a.official_checked

def test_available_ids_offline_skips_the_official_index(repo_root):
    net = FakeNet({}); a = available_ids(repo_root, cfg, omega, net, offline=True)
    assert net.fetched == [] and not a.official_checked and "skin.confluence" not in a.sources

def test_near_miss_names_a_case_only_difference(repo_root):
    assert near_miss(available_ids(repo_root, cfg, omega, NET), "plugin.video.AliveGR") == "plugin.video.alivegr"
```
`tests/test_make_preset.py` (`ARGS = ["--profile", profile, "--preset", "confluence-gr", "--name", "Confluence GR", "--kodi", "21", "--layouts", "plugin.video.umbrella", "--repo-root", repo_root]`; `printed(capsys)` extracts the JSON between the markers):
```python
def test_dry_run_prints_the_preset_and_writes_nothing(profile, repo_root, capsys):
    assert make_preset.main(ARGS, net=NET) == 0
    p = preset_from_dict(printed(capsys))
    assert [a.id for a in p.addons] == ["plugin.video.alivegr", "plugin.video.seren", "plugin.video.umbrella",
                                        "service.subtitles.greeksubs"]
    assert [a.category for a in p.addons] == ["live", "movies", "movies", "subtitles"]
    assert p.skin == SkinPart("skin.confluence", {"autoscroll": True, "homepath": "x"}) and p.language == {}
    assert p.subtitles == {"subtitles.languages": "English,Greek", "subtitles.fontsize": "44"}
    assert p.kodi_settings == {"general.addonupdates": "2"} and (p.kodi_min, p.kodi_max) == ("21.0.0", "21.89.99")
    assert p.addon_layouts == {"plugin.video.umbrella": {"sources.timeout": "30"}}
    assert not os.path.exists(os.path.join(repo_root, "presets", "presets.json"))

def test_top_level_addons_only(profile):
    info = installed_addons(LocalFS(), profile)
    assert top_level_addons(info, frozenset({"inputstream.adaptive"})) == ["plugin.video.alivegr", "plugin.video.seren",
        "plugin.video.thecrew", "plugin.video.umbrella", "service.subtitles.greeksubs"]

def test_unknown_addons_are_reported_and_left_out(profile, repo_root, capsys):
    make_preset.main(ARGS, net=NET)
    assert "Not served by the Hub, our tiers or Kodi's repo for Kodi 21: plugin.video.thecrew" in capsys.readouterr().out

def test_case_only_near_miss_is_named(profile, repo_root, capsys): ...   # profile folder plugin.video.AliveGR (id AliveGR) → "plugin.video.AliveGR: did you mean plugin.video.alivegr?"

def test_uncategorised_addons_stop_the_write(profile, repo_root, capsys):
    # remove seren from categories.json → main(ARGS + ["--write"]) == 3; "No category for: plugin.video.seren" printed; no presets.json

def test_suspect_login_settings_are_refused_without_their_values(profile, repo_root, capsys):
    # add <setting id="realdebridtoken">zz-secret</setting> to umbrella settings → main(ARGS) == 2;
    # "plugin.video.umbrella:realdebridtoken" in out and "zz-secret" not in out

def test_keepmap_logins_are_dropped(profile, repo_root, capsys):
    make_preset.main(ARGS, net=NET); assert "trakt.token" not in json.dumps(printed(capsys))

def test_device_and_remote_settings_never_appear(profile, repo_root, capsys):
    make_preset.main(ARGS, net=NET); out = json.dumps(printed(capsys))
    assert "audiooutput" not in out and "services.webserver" not in out and "custompath" not in out

def test_write_merges_and_bumps_the_version(profile, repo_root, capsys):
    # presets.json holds "other" and confluence-gr v1.0.3 → main(ARGS + ["--write"]) == 0 → confluence-gr "1.0.4", "other" unchanged
    # second identical run → still "1.0.4" and "No changes; confluence-gr stays v1.0.4" printed

def test_write_new_preset_starts_at_1_0_0(profile, repo_root): ...
def test_language_part_from_non_default_locale(profile, repo_root, capsys):
    # guisettings locale.language el_gr (non-default) + locale.country Greece → language == {"locale.language": "resource.language.el_gr", "locale.country": "Greece"}
def test_layouts_of_an_addon_that_is_not_installed_is_a_problem(profile, repo_root): ...   # --layouts plugin.video.nothere → 3
def test_offline_keeps_unverified_ids_and_says_so(profile, repo_root, capsys): ...   # --offline → greeksubs kept; "unverified" in out
def test_bump_version():
    assert bump_version("1.0.3") == "1.0.4" and bump_version("2") == "3" and bump_version("1.9.9.9") == "1.9.9.10"
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_presetlib.py tests/test_make_preset.py -q`
Expected: FAIL (`presetlib`, `make_preset` missing).

- [ ] **Step 3: Implement** `presetlib/indexes.py` and `make_preset.py` as in **Interfaces**.

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_presetlib.py tests/test_make_preset.py tests/test_hub_config.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tools/presetlib tools/make_preset.py tests/test_presetlib.py tests/test_make_preset.py
git commit -m "tools: make_preset.py turns a Kodi profile into a preset (top-level addons by category, skin, locale, subtitles, layouts; refuses logins)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 15: The preset check and its CI job (spec §6.5)

**Files:**
- Create: `tools/check_presets.py`, `tests/test_check_presets.py`
- Modify: `.github/workflows/wizard-ci.yml`

**Interfaces:**
- Consumes: Task 14's `presetlib.indexes`, `vagval.core.presets.parse_presets`, `keepmap.load_keepmap/credential_problems`, `rules.is_excluded_setting`.
- Produces: `python tools/check_presets.py [--repo-root .] [--presets …] [--categories …] [--keepmap …] [--sources …] [--offline]`; `main(argv: Optional[List[str]] = None, net: Optional[Any] = None) -> int` (`net` defaults to `hublib.feeds.Net()`, never made with `--offline`) returning 0 (prints `OK: <n> presets`) or 1 (prints one problem per line). Checks:
  1. `presets.json` parses with no problems (`parse_presets`; every problem is a failure).
  2. `categories.json`: schema 1, `categories` a non-empty list of unique `[a-z0-9_-]{1,32}` ids, every `addons` value in it; every preset addon's `category` is in `categories`.
  3. For every tier `tiers_for_range` gives for a preset: every addon id, the skin id, the language resource and every `addon_layouts` id is in `available_ids(...)`; otherwise `"<preset>: <id> isn't served for Kodi tier <tier>"` plus `" (did you mean <near miss>?)"` when there is one. `--offline` skips the official index and prints ids found nowhere else as `unverified` warnings (exit stays 0 for them). Without `--offline`, a `FeedError` reading the official index is a failure: `"cannot read Kodi's official index for <tier>: <error>"`.
  4. No `credential_problems` in any skin settings or layout (`"<preset>: login setting <addon:setting>"`).
  5. No `language`/`subtitles`/`kodi_settings` key matching `is_excluded_setting` (also caught by step 1; reported once).
  - `wizard-ci.yml`: add `presets/**`, `wizard/**` and `hub/**` to the push paths; new job `presets` (ubuntu-latest, Python 3.13): `python tools/check_presets.py --repo-root .` (network on: it reads Kodi's official index). The weekly schedule already there re-checks that upstream ids still exist.

- [ ] **Step 1: Write the failing tests**

`tests/test_check_presets.py` (reuse Task 14's `repo_root` and `NET` builders — move them into `tests/presets_fixtures.py` imported by both files; write `presets/presets.json` = `{"schema": 1, "presets": [preset_dict(addons=[alivegr live, umbrella movies, greeksubs subtitles])]}`):
```python
def test_good_presets_pass(repo_root, capsys):
    assert check_presets.main(["--repo-root", repo_root], net=NET) == 0 and "OK: 1 presets" in capsys.readouterr().out

def test_schema_problem_fails(repo_root, capsys): ...   # version "1.x" → 1, message names the preset
def test_unresolvable_id_fails_per_tier(repo_root, capsys):
    # addon plugin.video.nothere (category live) → 1; "confluence-gr: plugin.video.nothere isn't served for Kodi tier omega"
def test_case_only_id_fails_with_a_hint(repo_root, capsys):
    # addon plugin.video.AliveGR → "(did you mean plugin.video.alivegr?)"
def test_login_in_a_layout_fails(repo_root, capsys):
    # addon_layouts umbrella {"trakt.token": "abc"} → "login setting plugin.video.umbrella:trakt.token"
def test_suspect_in_skin_settings_fails(repo_root, capsys): ...   # skin settings {"session_key": "abcd"} → 1
def test_device_setting_fails(repo_root, capsys): ...   # kodi_settings audiooutput.audiodevice → 1
def test_unknown_category_fails(repo_root, capsys): ...   # category "music" → 1
def test_categories_file_itself_is_checked(repo_root, capsys): ...   # addons map value not in categories → 1
def test_official_index_unreachable_fails_loudly(repo_root, capsys):
    assert check_presets.main(["--repo-root", repo_root], net=FakeNet({})) == 1
    assert "cannot read Kodi's official index for omega" in capsys.readouterr().out
def test_offline_warns_about_unverified_ids_and_passes(repo_root, capsys):
    assert check_presets.main(["--repo-root", repo_root, "--offline"], net=FakeNet({})) == 0
    assert "unverified" in capsys.readouterr().out
def test_workflow_runs_the_check():
    wf = open(os.path.join(ROOT, ".github", "workflows", "wizard-ci.yml"), encoding="utf-8").read()
    assert "python tools/check_presets.py --repo-root ." in wf and "presets/**" in wf and "check_build" not in wf
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_check_presets.py -q`
Expected: FAIL (`check_presets` missing).

- [ ] **Step 3: Implement `check_presets.py`; edit the workflow** as in **Interfaces**.

- [ ] **Step 4: Run to see them pass**

Run: `"$PY" -m pytest tests/test_check_presets.py tests/test_make_preset.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tools/check_presets.py tests/test_check_presets.py tests/presets_fixtures.py tests/test_make_preset.py .github/workflows/wizard-ci.yml
git commit -m "tools: check_presets.py (schema, ids per Kodi tier, logins, denylist, categories) and its CI job" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 16: The owner's first preset (Confluence) and the categories file

**Files:**
- Create: `presets/categories.json`, `presets/presets.json`, `matrix/plugin.program.vagval/resources/presets.json` (bundled copy), `tests/test_published_presets.py`
- Modify (only if Step 5 needs it): `builds/keepmap.json` and `matrix/plugin.program.vagval/resources/keepmap.json` (identical; v2's test enforces it)

**Interfaces:**
- Consumes: `tools/make_preset.py` (Task 14), `tools/check_presets.py` (Task 15), the owner's real Kodi profile at `~/Library/Application Support/Kodi` (macOS; Kodi 21.1; skin.confluence; read only).
- Produces: a published-ready `presets/presets.json` with preset id `vagval-confluence`, name `VagVal Confluence`, Kodi 21; `presets/categories.json`; the bundled copy Task 17 refreshes at release.

`presets/categories.json` (seed: every Hub pick and our own addons; the owner edits it):
```json
{
  "schema": 1,
  "categories": ["live", "series", "movies", "sports", "kids", "subtitles", "tools"],
  "addons": {
    "plugin.video.alivegr": "live",
    "plugin.video.ert.gr": "live",
    "plugin.video.skai.gr": "live",
    "plugin.video.star.gr": "live",
    "plugin.video.antenna.gr": "live",
    "plugin.video.alphatv.gr": "live",
    "plugin.video.megatv.com": "live",
    "plugin.audio.eradio.gr": "live",
    "plugin.video.seriesly": "series",
    "plugin.video.otaku": "series",
    "plugin.video.umbrella": "movies",
    "plugin.video.pov": "movies",
    "plugin.video.prism": "movies",
    "plugin.video.fen": "movies",
    "plugin.video.fenlight": "movies",
    "plugin.video.seren": "movies",
    "plugin.video.jacktook": "movies",
    "plugin.video.novasports.gr": "sports",
    "plugin.video.cartoonsgr": "kids",
    "service.subtitles.a4ksubtitles": "subtitles",
    "service.subtitles.subtitles.gr": "subtitles",
    "service.subtitles.greeksubs": "subtitles",
    "service.subtitles.opensubtitles_by_opensubtitles_dualsub": "subtitles",
    "service.subtitles.opensubtitles-com": "subtitles",
    "plugin.video.themoviedb.helper": "tools",
    "plugin.video.youtube": "tools",
    "script.logviewer": "tools"
  }
}
```

- [ ] **Step 1: Write the failing tests**

`tests/test_published_presets.py`:
```python
import hub_fakes  # noqa: F401
import check_presets

def test_published_presets_parse_with_no_problems():
    presets, problems = parse_presets(read(os.path.join(ROOT, "presets", "presets.json")))
    p = find_preset(presets, "vagval-confluence")
    assert problems == [] and p.skin.id == "skin.confluence" and (p.kodi_min, p.kodi_max) == kodi_range_for_major(21)

def test_categories_cover_the_hub_video_and_subtitle_picks():
    cats = json.loads(read(os.path.join(ROOT, "presets", "categories.json")))
    picks = {i for s in json.loads(read(os.path.join(ROOT, "hub", "sources.json")))["sources"] for i in s["pick"]}
    assert cats["categories"] == ["live", "series", "movies", "sports", "kids", "subtitles", "tools"]
    assert {i for i in picks if not i.startswith("script.module.")} <= set(cats["addons"])

def test_bundled_presets_copy_parses():
    assert parse_presets(read(os.path.join(ROOT, "matrix", "plugin.program.vagval", "resources", "presets.json")))[1] == []

def test_check_presets_passes_offline_on_the_published_files():
    assert check_presets.main(["--repo-root", ROOT, "--offline"]) == 0
```

- [ ] **Step 2: Run to see them fail**

Run: `"$PY" -m pytest tests/test_published_presets.py -q`
Expected: FAIL (files missing).

- [ ] **Step 3: Write `presets/categories.json`** (content above).

- [ ] **Step 4: Dry-run the maker against the owner's profile**

Run:
```bash
"$PY" tools/make_preset.py --profile "$HOME/Library/Application Support/Kodi" --preset vagval-confluence \
  --name "VagVal Confluence" --description "Confluence skin, Greek subtitles and the owner's settings" \
  --kodi 21 --layouts plugin.video.umbrella --repo-root . \
  > /private/tmp/claude-501/s/441692777493/scratchpad/preset-dry-run.txt; echo "exit $?"
cat /private/tmp/claude-501/s/441692777493/scratchpad/preset-dry-run.txt
```
Expected: exit 0 and the printed preset. If the network to `mirrors.kodi.tv` is unavailable, add `--offline` and note it in the task report. Exit 3 for uncategorised addons: add each to `presets/categories.json` under the best-fitting category from the list above (live channels → `live`, debrid/scraper video addons → `movies`, subtitle services → `subtitles`, utilities → `tools`) and run again. Never print or copy setting values into the report.

- [ ] **Step 5: If the dry run exits 2, extend the keepmap**

Every `plugin.video.umbrella:<id>` (or other addon) it lists is a login: add an `"xml"` store entry for that addon with those setting ids to `builds/keepmap.json` and the same bytes to `matrix/plugin.program.vagval/resources/keepmap.json` (Phase B and resets then also carry these logins). Run Step 4 again until it exits 0.

- [ ] **Step 6: Write the preset and its bundled copy**

Run: `"$PY" tools/make_preset.py <same arguments as Step 4> --write && cp presets/presets.json matrix/plugin.program.vagval/resources/presets.json`
Expected: `Wrote vagval-confluence v1.0.0 to presets/presets.json`.

- [ ] **Step 7: Run the tests**

Run: `"$PY" -m pytest tests/test_published_presets.py tests/test_keepmap.py -q && "$PY" -m pytest -q -p no:cacheprovider`
Expected: PASS. The owner reviews the dry-run output (`/private/tmp/claude-501/s/441692777493/scratchpad/preset-dry-run.txt`) and adjusts categories at the device test (Task 18); re-running Step 6 bumps the preset version.

- [ ] **Step 8: Commit**

```bash
git add presets/categories.json presets/presets.json matrix/plugin.program.vagval/resources/presets.json tests/test_published_presets.py builds/keepmap.json matrix/plugin.program.vagval/resources/keepmap.json
git commit -m "presets: the owner's first preset (VagVal Confluence, Kodi 21) and the categories file" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 17: Version 2.0.0 packaging, README and the local release zip

**Files:**
- Modify: `matrix/plugin.program.vagval/addon.xml`, `README.md`, `tests/kodi/test_router.py` (addon.xml tests)
- Generated (local only): `matrix/zips/addons.xml`, `matrix/zips/addons.xml.md5`, `matrix/zips/plugin.program.vagval/addon.xml`, `matrix/zips/plugin.program.vagval/plugin.program.vagval-2.0.0.zip` (and `icon.png`/`fanart.png` there if the source ones differ from main's)

**Interfaces:**
- Consumes: everything above; `_repo_generator.py` (never overwrites an existing zip of the same version — Task 1 removed the stale one).
- Produces: wizard 2.0.0 source and its locally generated repository zip, committed on `wizard-presets`, not pushed.

addon.xml metadata (keep id, version `2.0.0`, provider, the two `<import>`s, both extension points):
- `<summary lang="en_GB">Install VAGVAL presets on Kodi 20, 21 and 22</summary>`
- `<summary lang="el_GR">Εγκατάσταση προρυθμίσεων VAGVAL σε Kodi 20, 21 και 22</summary>`
- `<description lang="en_GB">Pick a preset and untick what you don't want: video addons by category, the skin and language, Greek subtitles and their look, Kodi settings and the owner's addon settings. Kodi installs everything from its repositories, so it works on any device. A backup is made before any reset, and your logins are kept. Includes a DNS check with help for your device.</description>`
- `<description lang="el_GR">Διάλεξε μια προρύθμιση και ξετσέκαρε ό,τι δεν θέλεις: πρόσθετα βίντεο ανά κατηγορία, κέλυφος και γλώσσα, ελληνικούς υπότιτλους και την εμφάνισή τους, ρυθμίσεις Kodi και τις ρυθμίσεις πρόσθετων του δημιουργού. Το Kodi εγκαθιστά τα πάντα από τα αποθετήριά του, οπότε δουλεύει σε κάθε συσκευή. Πριν από κάθε επαναφορά γίνεται αντίγραφο ασφαλείας και οι συνδέσεις σου μένουν. Περιλαμβάνει έλεγχο DNS με οδηγίες για τη συσκευή σου.</description>`
- `<news>v2.0.0: presets instead of builds — choose the parts, On top or Smart reset, FULL reset, DNS check, Greek</news>`

README: replace the branch's "VAGVAL Wizard 2.0" section with "VAGVAL Wizard 2.0 — presets": what it does (presets, On top / Smart reset / FULL reset, DNS check, Kodi 20/21, 22 should work); "How to make a preset" (the Task 16 Step 4 command with `--write`; `presets/categories.json` is yours to edit; logins are refused — add an addon's login ids to both keepmap copies; `python tools/check_presets.py --repo-root .` before committing; CI runs it on every push); "Editing the DNS help" (edit `wizard/dns-help.json`; English and Greek for every platform; the wizard fetches it from Pages and keeps a bundled copy refreshed at each wizard release); "Releasing the wizard" (Step 4–6 below, and that pushing needs the owner's yes). Keep the Hub section from Task 1.

- [ ] **Step 1: Write the failing test** (replace v2's addon.xml tests in `tests/kodi/test_router.py`)

```python
def test_addon_xml_is_2_0_0_for_presets():
    root = ET.parse(ADDON_XML).getroot()
    assert (root.get("id"), root.get("version")) == ("plugin.program.vagval", "2.0.0") and VERSION == "2.0.0"
    assert {(i.get("addon"), i.get("version")) for i in root.iter("import")} == {
        ("xbmc.python", "3.0.1"), ("script.module.certifi", "2023.5.7")}
    meta = root.find("extension[@point='xbmc.addon.metadata']")
    assert meta.find("summary[@lang='en_GB']").text == "Install VAGVAL presets on Kodi 20, 21 and 22"
    assert meta.find("summary[@lang='el_GR']").text.startswith("Εγκατάσταση προρυθμίσεων VAGVAL")
    assert "presets instead of builds" in meta.find("news").text
```

- [ ] **Step 2: Run to see it fail**

Run: `"$PY" -m pytest tests/kodi/test_router.py -q -k addon_xml`
Expected: FAIL (summary still says builds).

- [ ] **Step 3: Edit `addon.xml` and `README.md`** as above.

- [ ] **Step 4: Refresh the bundled copies and run every test**

Run: `cp presets/presets.json matrix/plugin.program.vagval/resources/presets.json && cp wizard/dns-help.json matrix/plugin.program.vagval/resources/dns-help.json && "$PY" -m pytest -q -p no:cacheprovider`
Expected: PASS.

- [ ] **Step 5: Commit the source**

```bash
git add matrix/plugin.program.vagval README.md tests/kodi/test_router.py
git commit -m "wizard 2.0.0: presets texts in addon.xml (English, Greek), README for presets, DNS help and releasing" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 6: Generate the repository zip locally (the only `_repo_generator.py` run)**

Run: `test ! -e matrix/zips/plugin.program.vagval/plugin.program.vagval-2.0.0.zip && "$PY" _repo_generator.py && git status --short`
Expected: the generator reports a zip for `plugin.program.vagval (2.0.0)`; `git status --short` lists only paths under `matrix/zips/`: ` M matrix/zips/addons.xml`, ` M matrix/zips/addons.xml.md5`, ` M matrix/zips/plugin.program.vagval/addon.xml`, `?? matrix/zips/plugin.program.vagval/plugin.program.vagval-2.0.0.zip` (and possibly `icon.png`/`fanart.png` there). Anything outside `matrix/zips/` (for example `repo/` or `leia/`) → stop and investigate; do not commit it.

- [ ] **Step 7: Check the zip's contents**

Run:
```bash
"$PY" -c "import zipfile;n=zipfile.ZipFile('matrix/zips/plugin.program.vagval/plugin.program.vagval-2.0.0.zip').namelist();r='plugin.program.vagval/resources/';need=[r+'presets.json',r+'dns-help.json',r+'keepmap.json',r+'language/resource.language.el_gr/strings.po',r+'lib/vagval/core/presetrun.py'];print([x for x in need if x not in n],[x for x in n if '__pycache__' in x or x.endswith('.pyc') or 'catalog.py' in x])"
```
Expected: `[] []`.

- [ ] **Step 8: Commit the generated files (local only — not pushed)**

```bash
git add matrix/zips
git commit -m "release: plugin.program.vagval 2.0.0 (presets) zip — local, awaiting the owner's device test" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 18: Owner device acceptance (stop before any push)

**Files:** none changed. Uses `/private/tmp/claude-501/s/441692777493/scratchpad/scripts/range_server.py` (a static server with HTTP Range support: Kodi installs zips from an HTTP source with Range requests, which Python's `http.server` does not answer). If that scratchpad file is gone, report it rather than adding a server to the repo.

**Interfaces:**
- Consumes: the zip from Task 17; `presets/presets.json` is not on Pages yet, so the wizard falls back to its bundled copy (a 404 is not "offline"); `repository.vagval` 1.5 (the Hub) is live and serves the preset's Hub addons.
- Produces: the owner's verdict. Nothing is pushed, merged into `main` or released by this task.

- [ ] **Step 1: Serve only the test zip**

```bash
TEST=/private/tmp/claude-501/s/441692777493/scratchpad/kodi-local-test
rm -rf "$TEST" && mkdir -p "$TEST"
cp matrix/zips/plugin.program.vagval/plugin.program.vagval-2.0.0.zip "$TEST"/
ls "$TEST"   # exactly one file, so the owner can't pick the wrong zip
"$PY" /private/tmp/claude-501/s/441692777493/scratchpad/scripts/range_server.py 8765 "$TEST"   # run in the background
ipconfig getifaddr en0   # the Mac's address for other devices
curl -s -o /dev/null -w "%{http_code}\n" -H "Range: bytes=0-0" http://127.0.0.1:8765/plugin.program.vagval-2.0.0.zip   # expect 206
```

- [ ] **Step 2: Give the owner the install steps (in Greek, as they prefer)**

On each device: Settings → System → Add-ons → Unknown sources on; File manager → Add source → `http://127.0.0.1:8765/` on the Mac itself, `http://<Mac address>:8765/` on Windows or Apple TV; Add-ons → Install from zip file → that source → `plugin.program.vagval-2.0.0.zip`. Make a manual backup in the wizard first (Backup / Restore → Make a backup now). Point them at `/private/tmp/claude-501/s/441692777493/scratchpad/preset-dry-run.txt` to review the preset's addons and categories; if they change `presets/categories.json`, re-run Task 16 Step 6 and Task 17 Steps 4–8 (delete the local 2.0.0 zip first so the generator writes a fresh one) and serve the new zip.

- [ ] **Step 3: Acceptance checklist (spec §9) — the owner ticks each on Kodi 21.1 macOS at least, plus Windows and tvOS as available**

- [ ] Smart reset with VagVal Confluence, everything ticked: the addons are installed, Confluence and the chosen language show, Greek subtitles and their look (colour, size) are applied, Umbrella's layout is applied, a Trakt login made before is still there, and watched history is still there.
- [ ] Smart reset with Skin and Language unticked: the previous skin and language are still there afterwards.
- [ ] On top with only "Subtitles" ticked: only the subtitle settings change.
- [ ] FULL reset (asked twice): afterwards only the wizard, the repo, certifi and the binary addons remain; sound and picture still work; Backup / Restore brings everything back.
- [ ] DNS check on the plain home network shows "your provider's DNS" with the right macOS text; after setting the Mac's DNS to 1.1.1.1, "Check again" shows OK.
- [ ] Pulling the network in the middle of a preset install leaves a usable Kodi, and the next start resumes and finishes.
- [ ] The wizard reads in Greek when Kodi's language is Greek.

- [ ] **Step 4: Stop and report**

Stop the range server. Report each checklist item's result and anything the owner asked to change. Push, merge to `main`, publishing `presets/` and `wizard/` on Pages, and the repository release happen only after the owner's explicit yes for that step (their standing rule); a plan, this document or an earlier message is not that yes.
