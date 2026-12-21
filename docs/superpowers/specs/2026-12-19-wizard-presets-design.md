# VagVal Wizard — presets instead of builds — design

Date: 2026-12-19
Status: approved by owner 2026-12-19 (execute with subagents, no check-ins until the device test)
Builds on: `2026-10-20-wizard-v2-design.md` (wizard v2: written, reviewed, never released) and the VagVal Hub (`repository.vagval` 1.5, live since 2026-12-19, design on `main` at `docs/superpowers/specs/2026-12-19-vagval-hub-design.md`)
Replaces: wizard 1.6.1 (live; it lists no builds) and wizard v2's build model

## 1. Intent

The owner no longer wants ready-made builds. They want their friends (about 3 today, maybe the public later) to open the wizard and choose what they want:

1. which video addons, grouped by category (live TV, series, movies, …);
2. which skin, and the language Kodi shows;
3. the owner's **settings layouts**: Umbrella's settings, Greek subtitles and their look (colour, size, …), the owner's Kodi settings, and the skin's settings;
4. or simply a **preset** that bundles all of the above.

The wizard then does "something magic". It installs everything in the right order from the repositories, applies the settings, and it works on whatever device it runs on.

The owner also wants a **DNS check**, like the GR (G.K.N.) wizard has. If the device uses its internet provider's DNS instead of Cloudflare or another public resolver, the wizard explains, for that device, where to change it.

Why: less hassle for friends; nothing tied to one platform (the old build broke between Windows and Mac); no third-party addon code hosted by us (DMCA); the owner's tuned settings reach everyone.

## 2. What the owner decided (2026-12-19)

- **No ready-made builds.** Presets replace them.
- A preset is a list of parts the user can **untick**, e.g. install only the skin, or only the subtitles.
- Video addons are **grouped by category**.
- Settings layouts cover: **Umbrella settings, Greek subtitles, subtitle look (colour, size, …), Kodi settings, skin.**
- The user can apply a preset **on top** of what they have, or after a **smart reset**. A smart reset starts clean but keeps what the user didn't tick, **and keeps watched history and the library** (owner, 2026-12-19).
- At the very bottom of the menu there is also a **FULL reset**, which leaves only the repo and the wizard (owner, 2026-12-19).
- Saving their own settings is covered by a backup. A separate guisettings export isn't needed.
- **DNS check** as in the GR wizard. If it sees the provider's DNS (not Cloudflare or another public resolver), it shows **text instructions for the platform it is running on**, kept up to date.
- **No Android or LibreELEC test device**, so DNS help is **text only on every platform** in this version (owner, 2026-12-19).
- **The first preset uses the Confluence skin**, which is the owner's current skin and comes from Kodi's official repo. A skin of the owner's own may come much later.
- **Approach A** (§5): build it from wizard v2's code.

## 3. Goals

1. The wizard lists the presets made for the running Kodi version and shows each one's parts as a checklist. The user unticks what they don't want and installs.
2. **Nothing is downloaded as a zip.** Every addon, skin and language pack is installed by Kodi itself from a repository: the VagVal Hub, our own tiers, or Kodi's official repo. Each device therefore gets its own correct version and binaries.
3. The owner's settings layouts are applied exactly for the ticked parts. Unticked parts stay as the user has them.
4. **Never leave Kodi empty or broken.** A failed or interrupted install leaves a usable Kodi with the wizard in it, and a reset always makes a backup first.
5. **Logins survive a reset.** Trakt, debrid and OpenSubtitles logins come through the keepmap, as in v2. Presets never carry anyone's logins.
6. **Easy for the owner to make presets.** They set up a Kodi as they like and run one tool, and it writes the preset. A CI check refuses a preset that holds credentials, device settings, or addons no repository serves.
7. **DNS check plus per-platform help.** The help text lives in a file on the repo, so it can be updated without a wizard release.

## 4. Non-goals and anti-goals

**Non-goals:**
- Hosting addon zips, or any "build".
- Arbitrary addons outside presets. The owner can make an "everything" preset.
- Changing the device's DNS by itself, on any platform. Kodi has no DNS setting (verified in Kodi 21.3 and master source), and the owner has no Android or LibreELEC device to prove an automatic change on. An Android "open network settings" button and a LibreELEC nameserver change are future work.
- Our own skin (a possible far-future project).
- Kodi 18/19. Wizard on Kodi 20 and 21, Kodi 22 should work. This is unchanged from v2.
- Skin home-screen widget layouts beyond what the skin's own settings file holds.

**Anti-goals:**
- Any path that empties Kodi without a backup and without the wizard surviving.
- Device settings (audio output, screen, refresh rate) or remote-access settings travelling inside a preset. This is the Build_21 sanitize lesson.
- Anyone's token or password inside a preset.
- Silently replacing a user's addon with a different developer's fork. The id guard is the same as the Hub's.

## 5. Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| **A** | **Evolve wizard v2.** Keep its tested parts and replace the build model with a preset catalog: installs go through Kodi, settings are applied through Kodi | The most work of the three, but it reuses v2's 1,372-test safety: backup/restore, keepmap, the platform layer and maintenance. It delivers everything the owner asked for | **Chosen (owner)** |
| B | A new minimal wizard from scratch: pick a preset, untick, install | Faster to write, but loses v2's backup, reset safety and logins handling, or rewrites them | Rejected |
| C | Each preset is a meta-addon whose `<requires>` pulls its addons, plus a small settings service | The simplest and most Kodi-native. But there's no unticking, no reset or backup, and skin and language still need code | Rejected: it can't do "only the skin" |

## 6. The design

### 6.1 What stays from v2, what changes

| v2 part | In this design |
|---|---|
| `fs.py`, `kodi/env.py` (xbmcvfs file layer, platform detection, `install_addon` with confirmation, `set_enabled`, `refresh_repos`, `set_skin` with the keep-skin dialog, `force_close`) | **Kept.** Extended with `set_kodi_setting` (JSON-RPC `Settings.SetSettingValue`), `set_addon_setting` (`xbmcaddon.Addon(id).setSetting`), and a DNS probe |
| `keepmap.py` + `keepmap.json` | **Kept.** It saves and restores logins around a reset, and the preset maker uses it to refuse credentials |
| `rules.py` (device and remote-access denylists), `overlay.py` (`extract_overlay`) | **Kept** for capturing Kodi settings into a preset |
| Backup/Restore (`package.py` backup side, `staging.py`, `validate.py` for backups, `apply.py` restore) | **Kept.** Automatic backup before a reset, and manual Backup/Restore in the menu |
| `record.py` (wizard folder, markers across a restart), `firstrun.py` (service on the next start) | **Kept and repurposed.** The marker now names a preset plus the chosen parts, instead of a build |
| `maintenance.py`, `space.py`, `versions.py` | **Kept** |
| `catalog.py` (builds.json), `download.py` (build zips), `manifest.py`/`package.py` build side, `make_build.py`, `check_build.py`, build CI | **Replaced** by the preset catalog, `make_preset.py` and `check_presets.py` (§6.2, §6.5). Small JSON downloads (catalog, keepmap, DNS help) stay |
| UI (`ui.py`, `router.py`): Builds screen, Fresh/Update | **Reworked** into Presets → Checklist → Mode, plus a DNS screen (§6.3) |

The addon id stays `plugin.program.vagval` and the version is **2.0.0**. v2 was never released, so 1.6.1 users go straight to 2.0.0.

### 6.2 The preset catalog

`presets/presets.json` on Pages (`https://vagval.com/repo.vagval/presets/presets.json`). It is plain JSON and readable, and CI validates it. One file holds all presets.

Per preset:
- `id`, `name`, `description`, `version`, and a Kodi range as internal `xbmc.addon` versions (same tiers as the Hub).
- **Parts.** Each part is something the user can untick:
  - `addons`: list of `{id, category, name?, replaces?: [old ids], login_hint?}`. `category` is one of the owner's categories (e.g. `live`, `series`, `movies`, `sports`, `kids`, `subtitles`, `tools`). The user can untick a whole category or single addons.
  - `skin`: `{id, settings: {setting id → value}}`. The settings are the skin's own (`addon_data/skin.<id>/settings.xml`).
  - `language`: `{locale.language: "resource.language.el_gr", plus optional locale.* such as country and keyboard layouts}`. The language resource addon is installed first.
  - `subtitles`: Kodi settings for subtitle languages, default subtitle service and look (`subtitles.*`, `locale.subtitlelanguage`).
  - `kodi_settings`: other Kodi settings (id → value) the owner changed. Captured with v2's `extract_overlay` rules, so device and remote-access settings never appear.
  - `addon_layouts`: `{addon id → {setting id → value}}`, e.g. Umbrella's. Only addons the owner chose, and never keepmap credential settings.
- Each addon in a layout must also be installed, by the preset or already present. Otherwise its layout is skipped with a note.

Any id must come from the Hub, our own tiers, or Kodi's official repo for that tier, and CI checks this (§6.5). `replaces` lists old addon ids to remove first. Example: the capitalised `plugin.video.AliveGR` from Build_21 blocks the new `plugin.video.alivegr` on Windows and macOS (case-insensitive folders, found in the 2026-12-19 test).

### 6.3 Screens

These are plain directory listings and dialogs (v2's call, so they work with every skin), in **English and Greek** (my call: Greek `strings.po` added; Kodi picks by its language).

1. **Home:** Presets, DNS check, Backup/Restore, Maintenance, About, and, last and set apart, **FULL reset** (§6.4a). If a preset was applied and its catalog version moved, it shows "Preset X has updates".
2. **Presets:** the presets for this Kodi version (name, short description). If there are none, a message says which Kodi versions have presets.
3. **Checklist** (per preset): a multi-select dialog, everything ticked by default, grouped as:
   - addons by category, with category headers that toggle their group;
   - Skin;
   - Language;
   - Subtitles;
   - Kodi settings;
   - each addon layout.
4. **Mode:**
   - **On top**: nothing is removed. Install the ticked parts and apply their settings.
   - **Smart reset**: an automatic backup, saving logins, then the smart removal (§6.4a), then the ticked parts.
   - A short summary of what will happen, naming what will be removed and what will be kept, and Continue.
5. **Progress and result:** one line per step. The final summary lists what succeeded, what didn't (with a retry action), and the login hints (e.g. "Open Umbrella → Settings → Accounts to sign in to Real-Debrid").

### 6.4a Smart reset and FULL reset

Both start with an **automatic backup** (v2 format) and **save logins, favourites and sources** through the keepmap. Both keep **device settings**: audio output, screen and the other entries in `rules.py`'s device denylist, so the TV still shows a picture and plays sound. Both keep this platform's **binary addons** (on Windows their DLLs are locked, and Kodi would reinstall them anyway) and `script.module.certifi` (a wizard dependency). This is all my call.

**Smart reset** (owner: "start clean, but keep what I didn't tick"). It removes every addon and its `addon_data`, plus caches, thumbnails and packages, **except**:
- always: the wizard, `repository.vagval`, `script.module.certifi`, this platform's binary addons, **the library and watched history** (`userdata/Database/MyVideos*`, `MyMusic*`), favourites, sources, and restored logins;
- **Skin unticked:** the user's current skin, its `addon_data` and its dependency closure (from the skin's `addon.xml` `<requires>`);
- **Language unticked:** the user's current `resource.language.*` addons and their `locale.*` settings;
- **an addon row unticked:** that addon and its `addon_data`, if the user already has it, plus its dependency closure;
- **Subtitles / Kodi settings / an addon layout unticked:** those settings stay as the user had them.

Addons that aren't in the preset at all are removed. That is the "reset" part.

`guisettings.xml` is never deleted. Only the ticked parts' values are written into it afterwards.

**FULL reset** (owner: "only repo & wizard"). This is the last Home item, behind a double confirmation that names exactly what goes. It removes:
- **every** addon and `addon_data` except the wizard, `repository.vagval`, `script.module.certifi` and this platform's binary addons;
- favourites and sources;
- **the library and watched history** (my call: a full reset is truly clean; the backup has them);
- every Kodi setting except device settings. `guisettings.xml` is rewritten to hold only the device-denylist entries, and Kodi fills in defaults on start.

FULL reset installs nothing afterwards. The user then opens Presets if they want one.

### 6.4 Install flow

**Phase A (in the wizard UI):**
1. Pre-flight: Kodi version in range, network, the catalog reachable, and free space for the backup if Smart reset.
2. Ensure `repository.vagval` is installed, enabled and refreshed (`UpdateAddonRepos`), so Hub addons resolve.
3. **Smart reset only:**
   1. automatic backup (v2 format);
   2. save logins, favourites and sources through the keepmap;
   3. write a marker: `{preset id, version, ticked parts, mode}`;
   4. run the smart removal (§6.4a), built on v2's fresh-install removal in `apply.py` with a protect list computed from the unticked parts;
   5. force-close (v2's choice). Phase B runs on the next start. tvOS/iOS users are told to reopen Kodi.
4. **On top:** write the same marker and run Phase B right away, without closing Kodi.

**Phase B (the service on the next start, or straight away for On top), resumable from the marker:**
1. Remove addons listed in `replaces`, if present and ticked.
2. Install the ticked addons in order, through Kodi (`InstallAddon` plus confirmation, as v2's `install_addon`):
   1. the language resource;
   2. the skin;
   3. the addons, by category order then preset order.

   Kodi resolves dependencies itself. Wait for each install with a timeout, and record failures without stopping.
3. Apply Kodi settings for the ticked parts with JSON-RPC (`Settings.SetSettingValue`): language, subtitles, kodi_settings. Then switch the skin (v2's `set_skin` handles the keep-skin dialog) and write the skin settings.
4. Apply addon layouts with `xbmcaddon.Addon(id).setSetting`. This goes through Kodi's own settings layer, so it works on tvOS and doesn't need the addon to have run once.
5. Smart reset: restore logins, favourites and sources (keepmap).
6. Write an install record (preset, version, parts), remove the marker, and show the summary.

Every step is idempotent. If Kodi is killed mid-way, the next start resumes from the marker.

### 6.5 The preset maker and CI (owner's side)

`python tools/make_preset.py --profile "<Kodi home>" --preset <id> --name "…" --kodi 21 [--layouts plugin.video.umbrella,…] [--write]`
1. Read the profile:
   - installed addons, keeping only those served by the Hub, our tiers or the official repo (unknown ones are reported);
   - the current skin and its settings;
   - `locale.*` and `subtitles.*`;
   - the remaining non-default Kodi settings via `extract_overlay`;
   - the settings of each `--layouts` addon from `addon_data/<id>/settings.xml`.
2. Drop anything the keepmap marks as a credential, and anything `rules.py` marks as a device or remote-access setting. Refuse if a credential value would remain.
3. Print the preset for review. Assign categories from `presets/categories.json`, the owner's addon id → category map, which they can edit. With `--write`, merge it into `presets/presets.json` and bump that preset's version.

CI `check_presets.py` validates on push:
- the schema;
- every id resolvable for its Kodi tier (Hub index, our tiers, official index);
- no credential setting ids with values;
- no denylisted setting ids;
- the categories are known.

### 6.6 Hosting and updates

- `presets/presets.json`, `presets/categories.json`, `wizard/dns-help.json` and `builds/keepmap.json` are all on Pages (`main`). No release assets.
- The wizard fetches them over TLS (v2: always verified, certifi fallback) and caches the last good copy. It falls back to the copy bundled in the wizard.

### 6.7 DNS check and help

- **Check:** ask a leak-test service which resolvers the device's lookups arrive from, as the GR wizard does with bash.ws. Classify by resolver owner:
  - known public resolvers (Cloudflare, Google, Quad9, AdGuard, NextDNS, …) mean **OK**;
  - otherwise, **"Your provider's DNS"**, with the provider name.
  - The service choice is left to the builder (§9). The wizard sends nothing else.
- **Help:** detect the platform (`System.Platform.*`: Android, Windows, macOS, iOS, tvOS, Linux, plus LibreELEC/CoreELEC via `/etc/os-release`). Show that platform's text from `wizard/dns-help.json`:
  - Android 9+: Settings → Network → Private DNS → `one.one.one.one`;
  - Android TV and Fire TV: manual DNS on the network connection, or the router;
  - Apple TV and iOS: Wi-Fi → Configure DNS → Manual;
  - Windows 10/11 and macOS: the exact settings path;
  - router: a generic note.

  In this version the help is **text only on every platform**. There is no test device for an Android settings button or a LibreELEC nameserver change (owner). After the user changes DNS, offer "Check again".
- The help text must be current for 2026 OS versions when written. Updating it is a JSON edit on Pages.

## 7. Constraints

- Python 3.8 (Kodi 20/21 on Windows); no modules removed in 3.12+. Kodi 22 (Python 3.14) should work.
- No third-party Python dependencies beyond what Kodi ships, plus `script.module.certifi` (v2).
- All file access through `xbmcvfs` (tvOS).
- Free hosting only (Pages). Presets are small JSON.
- The owner's standing rule: every change is shown working on the owner's own Kodi before anything is pushed or released, and each push or release needs their yes.
- Before Phase B can rely on Hub ids, it needs the Hub repository installed. The wizard is served by that same repository, so it is normally there.

## 8. Security and legal notes

- Presets carry no logins, by construction and through the CI check. Device and remote-access settings are denylisted (`rules.py`, as after the Build_21 sanitize).
- Installs go through repositories the user already trusts (the Hub and the official repo). The wizard itself downloads only JSON.
- The DNS check contacts one third-party test service (named in the UI) only when the user presses it.

## 9. Left to the builder (prove on real devices)

- Driving `InstallAddon` confirmations and waits on Kodi 21 and 22, including dependency prompts. v2's `install_addon` is the starting point.
- Which DNS leak-test service to use, and how to map resolver ASNs to "public resolver" names.
- How the smart reset finds the current skin's and kept addons' dependency closure (installed `addon.xml` files), and how FULL reset rewrites `guisettings.xml` to device entries only, proven on Windows (locked files) and tvOS (xbmcvfs).
- The exact category list (start from: live, series, movies, sports, kids, subtitles, tools). Whether category headers in the multi-select are separate rows or prefixes.
- Whether `xbmcaddon.Addon(id).setSetting` covers every Umbrella setting type. Otherwise fall back to writing `settings.xml` through `xbmcvfs` before first run.
- Merging `origin/main` (Hub, wizard 1.6.1, at 9640bc4 or later) into the `wizard-presets` branch. The local `main` branch is stale, so fetch first. Keep main's repository addon and hub files, and v2's wizard files.

**Acceptance** (owner's devices; Kodi 21.1 on macOS at least, plus Windows and tvOS as available):
- **Smart reset** with the owner's first preset (Confluence), everything ticked: addons installed, Confluence and the chosen language shown, Greek subtitles and look applied, Umbrella's layout applied, a pre-existing Trakt login kept, and watched history still there.
- **Smart reset** with Skin and Language unticked: the user's previous skin and language are still there afterwards.
- **On top** with only "Subtitles" ticked: only subtitle settings change.
- **FULL reset:** afterwards only the wizard, the repo, certifi and the binary addons remain, device audio and screen still work, and Restore brings everything back.
- The **DNS check** shows "provider DNS" on the plain home network, with the right platform text. After switching the Mac to 1.1.1.1, it shows OK.
- Pulling the network mid-install leaves a usable Kodi, and the next start resumes.

## 10. Calls I made that the owner hasn't confirmed

- Version **2.0.0**, same addon id, built on the `wizard-presets` branch from `wizard-v2`. v2's build model is never released.
- Presets live in one `presets/presets.json` on Pages. Categories come from an owner-edited `presets/categories.json`.
- UI in **English and Greek**.
- Ticked parts take the owner's values even where the user had changed them. Unticked parts are untouched.
- An automatic backup before a smart or FULL reset, which also saves logins.
- Both resets keep device settings, this platform's binary addons and certifi. FULL reset also clears the library and watched history; smart reset keeps them.
- FULL reset installs nothing afterwards.
- Login hints per addon in the final summary, instead of automated logins.
- An "updates available" notice when an applied preset's version moves.
- `replaces` handles renamed addons such as AliveGR.
- The DNS check contacts a test service only when pressed. The help text is fetched from Pages.
