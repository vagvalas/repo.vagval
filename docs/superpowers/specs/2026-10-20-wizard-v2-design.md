# VAGVAL Build Wizard v2 — design

Date: 2026-10-20
Status: approved by owner 2026-10-20
Replaces: `plugin.program.vagval` 1.6 (rewrite, not a patch)
Background: `../../../../AUDIT-2026-10-18.md` (the repo audit)

## 1. Intent

A Kodi build wizard that lets someone open it, see the builds made for **the Kodi version they are running**, pick one, and end up with a working build. The same build has to work on Windows, macOS and Apple TV (tvOS), it never leaves them with a broken or empty Kodi, and their own logins survive the install.

Users, in order: the owner (vagvalas), their friends, then the public. Most installs are on Windows. macOS and tvOS are first-class targets.

Why now: the current wizard (1.6) and its only build (`Build_21.x.zip`) are broken across platforms. The old wizard isn't worth patching. v2 is the final shape.

## 2. What the owner said (decided)

- The wizard **lists every available build for each Kodi version**, filtered to the Kodi it is running on.
- It **keeps some of the user's settings** across an install.
- Flow: **download the build's zip → unpack it → force-close Kodi**. The build is in place when Kodi next starts.
- It must work **across Windows, macOS, tvOS** (plus Linux/iOS as the old goal stated). The DLL breakage must be gone.
- It is a **full-fledged wizard** in the spirit of GkBuild, for the owner, friends and the public.
- **The wizard must run on Kodi 20 and 21, and builds are made for those two.**
- Kodi 18 and 19 get **no builds and no wizard**. The old plugins the repo already serves them (e.g. Seren Py2 for 18) stay available as an **archive**. That is a repo concern, outside this design (see §5).
- A rewrite, not partial fixes.

### 2a. Prior art: GkBuild (the owner's reference)

The owner pointed at GkBuild: `https://grecotm.club/repo/repository.GRwizard.zip` → `repository.gknwiz` → `plugin.program.G.K.N.Wizard` 3.6.9 (Py3), with a separate 2.4.8 (Py2) for Kodi ≤18. It is a rebrand of Surfacingx's 2015 "Aftermath" wizard, the same code family as OpenWizard. Read 2026-10-20.

What it does, and what v2 takes from it:

| GkBuild | v2 |
|---|---|
| **One catalog, many builds, grouped by Kodi version.** A text file lists 15 builds from several Greek builders (ManaLAB, World, GKoBu, Je4M, Sorbetto, Daltons, Neo) across Kodi 19.5 / 20.5 / 21.3. Fields per build: name, version, url, gui, kodi, theme, icon, fanart, preview, adult, description, info. | Same idea, as JSON with a checksum and a Kodi *range* (§7.2). |
| Save Trakt / debrid / other logins before install, restore after. | Same, driven by a data file (keepmap) that can be updated without a new wizard release. |
| **Binary addons:** IDs written to `build_binaries.txt`, installed for the current platform on next start, failures retried on the following start. Backups ask whether to include binaries. | Same principle (§7.6 Phase B). Binaries are never in a build zip at all. |
| **"GuiFix"**: a second zip holding `guisettings.xml`, applied in a second pass with a second force-close. | Replaced by the one-step settings overlay (§7.5), which also avoids shipping device settings. |
| Fresh start = delete everything except an exclude list. Enable addons by writing the Addons DB directly. | Fresh install with a protect-list (§7.6). Enabling method left to the builder (§9). |
| Force close = `os._exit(1)`. | Same (owner's choice). |
| Themes per build, skin swap, maintenance tools, log uploader, speed test, APK installer, notifications window. | Maintenance + notifications kept. Themes, speed test and APK installer are out (§5). |
| Installing a build needs a **5-digit access code** fetched from their server. | No access code (my call). |
| Config file obfuscated (60 nested base64/zlib layers). | Plain, readable source. |

## 3. Why the current build breaks across platforms (root causes, verified)

These are the problems v2 exists to remove. All were found in `Build_21.x.zip` (2025-01-27).

| Cause | Effect |
|---|---|
| Ships `addons/inputstream.adaptive`, `peripheral.joystick`, `vfs.rar`, `vfs.libarchive` with **Windows `.dll`** files (`platform=windows-x86_64`) | Those addons fail on macOS / Linux / Android / tvOS. Streams needing inputstream.adaptive (YouTube, many video addons) don't play. |
| Ships `userdata/Database/Addons33.db` | Kodi believes the Windows binaries are installed and doesn't fetch the right ones for the new device. |
| Ships the whole `userdata/guisettings.xml`, which includes `audiooutput.passthroughdevice = DIRECTSOUND:{…}\|HDMI - 3 - ARZOPA-27`, `videoscreen.screenmode = WINDOW`, `videoscreen.resolution = 15` | Wrong audio output, a windowed screen and the wrong resolution on every other device. |
| Ships `Thumbnails/` (15 MB), `Textures13.db`, library / EPG / TV databases, addon cache DBs | Bloat, and stale caches that point at files that no longer exist. |
| Wizard deletes `addons/` and `userdata/` **even when the download failed** | A flaky connection leaves an empty Kodi. |

## 4. Goals

1. **One build zip runs on every platform.** It contains nothing tied to a platform: no binary addons, no device settings, no databases.
2. **Safe install.** Nothing on the device is touched until the build is fully downloaded, its checksum verified and the zip unpacked into a staging area. Any failure before that point leaves Kodi exactly as it was.
3. **Builds per Kodi version.** The wizard shows only the builds whose Kodi range matches the running Kodi, and says so when there are none.
4. **Keep the user's logins** (Trakt, Real-Debrid, Premiumize, AllDebrid, TorBox, OpenSubtitles and similar) by default, plus their favourites and sources.
5. **After the first restart, the build is complete with no manual steps:**
   - addons enabled
   - this platform's binary addons installed
   - logins restored
   - addons still receive updates from their repositories
6. **Easy to make builds.** The owner points a tool at a Kodi profile they have set up, and it produces a correct, cross-platform build plus its catalog entry.
7. **Safe to publish.** A build can't accidentally contain the owner's own logins.

## 5. Non-goals

- Installing arbitrary addons or repos on request (the wizard installs builds, not single addons).
- Updating Kodi itself, APK/installer downloads, speed tests, IPTV setup.
- "Recipe" builds that install everything live from third-party repos. The owner chose the zip model. Binary addons are the only thing installed live (§7.6).
- Changing which addons the repo hosts, or the repo generator / CI for addon updates. That is a separate project (audit Phases 1–2). It includes keeping the Kodi 18/19 plugins as a frozen archive tier. Feasible: the repository addon already serves `leia/` to 18 via `<dir maxversion>`, and frozen zips cost nothing to keep.
- Builds for, or running the wizard on, Kodi ≤19.

## 6. Anti-goals (failure even if it "works")

- A failed or cancelled install that leaves Kodi empty, half-installed, or without the wizard.
- One platform's binaries or device settings (audio device, screen mode, resolution, refresh rate) reaching another device.
- A public build that contains the owner's (or anyone's) tokens or passwords.
- Tracking, analytics or phoning home beyond fetching the catalog and the build.
- Touching anything outside Kodi's own data folder.

## 7. The design

### 7.1 Parts

| Part | What it is | Where it lives |
|---|---|---|
| **Wizard addon** | `plugin.program.vagval` **2.0.0**. Same addon ID, so everyone who has 1.x upgrades through the repo. Contains the UI plus a startup service. | `repo.vagval`, served in the Kodi tiers it supports |
| **Build catalog** | `builds.json`: the list of builds | GitHub Pages: `https://vagval.com/repo.vagval/builds/builds.json` |
| **Build packages** | One zip per build version, containing a `build.json` manifest | GitHub Release assets on `vagvalas/repo.vagval` (Pages has a 1 GB site limit; release assets don't count against it) |
| **Save-data map** | `keepmap.json`: which settings of which addons are "logins" | Shipped inside the wizard, with an updated copy fetched from Pages, so new addons can be covered without a wizard release |
| **Build maker** | A desktop Python script (runs on macOS/Windows/Linux) that turns a reference Kodi profile into a build zip + manifest + catalog entry | `repo.vagval/tools/` |
| **Build check** | A GitHub Action that rejects a build zip containing binaries, databases, device settings or credentials, or a wrong checksum | `repo.vagval/.github/workflows/` |

### 7.2 Catalog (`builds.json`)

Each entry has:
- id, display name, short description, preview image, changelog
- build version
- **Kodi range** as internal `xbmc.addon` versions, not marketing numbers. Omega reports `21.x.0`, Piers RCs report `21.90.x`. So "Kodi 21" is `21.0.0`–`21.89.99` and "Kodi 22" is `21.90.0` and up.
- zip URL, size, sha256
- the skin it uses
- optionally "minimum free space"

The wizard compares against the running Kodi's `xbmc.addon` version, the same rule repositories use.

### 7.3 Build package (zip)

```
build.json                 manifest (below)
addons/<id>/...            Python / resource / skin / repository addons only
userdata/addon_data/...    addon settings from the allowlist (no caches, no DBs except allowlisted settings DBs)
userdata/<files>           allowlisted files: favourites.xml, sources.xml, advancedsettings.xml, keymaps/, playlists/
```

`build.json` (manifest):
- build id + version, Kodi range, skin id
- `binary_addons`: binary addon IDs the build needs (e.g. `inputstream.adaptive`, `inputstream.ffmpegdirect`, `vfs.rar`). Installed per platform on first start (§7.6).
- `enable`: every addon ID in the zip that must be enabled.
- `settings`: Kodi setting id → value pairs (the **settings overlay**, §7.5). **Never** a full `guisettings.xml`.
- `repositories`: repo IDs in the build, used to refresh repos and as the origin when wiring addon updates.

**Never in a build:**
- binary addons (anything whose `addon.xml` has `library_*` attributes, a platform other than `all`, or `.dll/.so/.dylib/.pyd` files)
- `userdata/Database/`, `Thumbnails/`, `addons/packages/`, `addons/temp/`, `*.log`, `guisettings.xml`, `profiles.xml`, `peripheral_data/`
- addon cache databases
- any value of a setting the keepmap lists as a credential

### 7.4 Wizard screens

My call, modelled on what the owner described plus what public users need.

1. **Home**
   - The installed build and version, if any.
   - "Update available" when the catalog has a newer version of that build.
   - Entries: Builds, Save data, Backup/Restore, Maintenance, About.
2. **Builds** — the builds for this Kodi version, each with name, version, size and short description.
   - Selecting one opens a details view: preview, changelog, size, skin.
   - Two buttons: **Fresh install** / **Update (keep my stuff)**.
   - If the Kodi version has no builds, a clear message saying which Kodi versions do have builds.
3. **Save data** — toggles for what survives **any** install, Fresh or Update. All on by default:
   - logins (from keepmap)
   - favourites
   - sources
   - (my call: off by default) advancedsettings
4. **Backup / Restore**
   - Make a backup of the current setup. It is a **real rollback** (my call): `addons/` minus binary addons and `packages/`, plus `userdata/` minus `Thumbnails/` and caches. The binary addon IDs are listed, so Restore reinstalls them for the platform, exactly like a build.
   - Restore one.
   - The install flow makes one automatic backup before every install (§7.6), so there is always a way back. Only the newest automatic backup is kept.
5. **Maintenance** — clear cache, clear packages, clear thumbnails, view the Kodi log.
6. **Startup notice** — at Kodi start, a single non-blocking notification when the installed build has an update. No more often than once a day.

All text in English. Greek is a later option (my call).

### 7.5 Settings overlay instead of `guisettings.xml`

The build carries only the Kodi settings the owner deliberately changed, as id → value pairs: skin, language/region, subtitle languages, and the like. The build maker extracts them from the reference profile's `guisettings.xml`, keeps the non-default values, and **drops device settings** on a fixed denylist:
- `audiooutput.*device*`, `audiooutput.passthrough*`
- `videoscreen.*`
- `videoplayer.adjustrefreshrate`
- anything else that names hardware

It also drops **login and remote-access settings** (added 2026-10-20). Build_21.x shipped `services.webserver = true` with the owner's non-default `services.webserverpassword`, plus `services.esallinterfaces = true` and `services.zeroconf = true`. That opened every installer's Kodi to remote control on their network with a password readable from the zip. The overlay never carries:
- `*password*`, `*username*`
- `network.httpproxy*`
- `services.webserver*`
- `services.esallinterfaces`
- `services.zeroconf`
- `services.airplay*`
- `services.upnp*`

The owner can review and edit the list before publishing.

At install time the wizard **merges** the overlay into the device's own `guisettings.xml`. That keeps the device's audio and screen settings and changes only the build's values. Then it force-closes Kodi so nothing overwrites the merged file.

Skin settings travel as `userdata/addon_data/skin.<id>/settings.xml`. Kodi stores them per skin, so they are safe to ship.

### 7.6 Install flow

**Phase A — while Kodi runs (wizard UI)**
1. Pre-flight:
   - Kodi version is in the build's range.
   - The catalog entry is reachable.
   - Enough free space for zip + staging + the automatic backup. If there is room for the install but not the backup, ask before continuing without one.
2. Download to the wizard's own data folder, with progress and cancel. Retry on drop. Verify size and **sha256**. On any failure: delete the partial file, explain what happened, **stop**. Nothing else has changed.
3. Unpack into a staging folder. Check that `build.json` is present and that the zip contains nothing from the "never" list. On failure: remove staging, stop.
4. **Both modes:** write an automatic backup (Backup/Restore format), then save the "keep" data from Save data into the wizard's folder:
   - logins read through keepmap, from `settings.xml` or from an addon's own settings DB (Fen-style)
   - favourites, sources
5. Apply:
   - **Fresh install:** remove the current `addons/` and `userdata/` content, **except**:
     - the wizard itself and its data folder
     - binary addons already installed for this platform (they are correct for this device, and on Windows their DLLs are locked anyway)
     - the device's `guisettings.xml` (merged, not replaced)
     - files Kodi holds open
   - **Update (my calls):**
     - The build wins for every file it ships, including addon and skin settings, so build fixes reach existing users. Logins, favourites and sources are then restored on top in Phase B, the same as Fresh.
     - Addons and repos that the *previous version of the same build* installed, and the new version dropped, are removed. Addons the user installed themselves are kept.
     - This needs an **install record**: the build id/version and the list of addon IDs it installed, written at the end of every install.
   - Then, in both modes: move the staged files into place, merge the settings overlay into `guisettings.xml`, and write a "first start pending" marker naming the build and version.
6. Tell the user Kodi will now close, then **force-close Kodi** (the owner's choice; it stops Kodi writing its in-memory settings back). On tvOS/iOS, tell the user to reopen Kodi themselves.

**Phase B — next Kodi start (wizard service, runs once per marker)**
1. Install the manifest's `binary_addons` for this platform from Kodi's official repo, skipping any already present. On iOS/tvOS they are built into Kodi, so this step only checks they exist.
2. Enable every addon in `enable`. Refresh repositories so update checks see the build's repos, and make sure the installed addons keep receiving updates from their repos (see §9).
3. Restore saved logins and keep-files.
4. Apply anything from the overlay that couldn't be written before the restart (e.g. settings Kodi only accepts at runtime).
5. Show one summary:
   - **"Build X vX ready"**
   - or what didn't finish (e.g. "inputstream.adaptive couldn't be installed — retry from Maintenance"), with a retry action
6. Remove the marker. Record installed build id + version for the Home screen and update checks.

If Phase B is interrupted (Kodi killed, tvOS storage purge), the marker is still there, so it runs again on the next start.

### 7.7 Kodi versions and Python

| Kodi | Python | Wizard | Builds |
|---|---|---|---|
| 22 Piers (RC now) | 3.14 | should run (my call), not acceptance-tested until final | none until the owner makes one |
| **21 Omega** | 3.8 on Windows, 3.11 elsewhere | **must run** (owner) | **yes** (owner) |
| **20 Nexus** | 3.8 on Windows, 3.11 elsewhere | **must run** (owner) | **yes** (owner) |
| 19 Matrix | 3.8 | not supported. The wizard declares `xbmc.python` 3.0.1 (Kodi 20+) so 19 can't install it (my call) | no |
| 18 Leia and older | 2.7 | no | no. Archive plugins only, via the repo |

Wizard code must run on **Python 3.8** (Kodi 20/21 on Windows), and must not use modules removed in 3.12+ (`imp`, `distutils`, `asyncore`, `cgi`, `imghdr`), so it keeps working on Kodi 22 (Python 3.14).

### 7.8 Platform rules

- **All file reads and writes go through Kodi's file layer (`xbmcvfs`).** On tvOS, `userdata/*.xml` is backed by system preferences, not files, so `open()`/`shutil` silently do nothing there.
- **Windows:** loaded DLLs and open databases are locked. The flow must never need to delete a locked file in order to succeed.
- **macOS:** the Kodi home folder is `~/Library/Application Support/Kodi`. No special handling expected.
- **tvOS:** binary addons are built into the app. The Kodi folder can be purged by the OS, so Phase B is re-runnable. tvOS needs a large enough "free space" check because build + staging + backup sit in the same limited cache space.
- **TLS (my call):** certificate checks always on. If the platform's own certificates fail, use the CA bundle from `script.module.certifi` (a wizard dependency, in Kodi's official repo). Never disable verification. The reason 1.6 disabled it is unknown.
- **Linux:** Kodi's official repo usually has no Linux binary addons; distros package them (e.g. `kodi-inputstream-adaptive`). Phase B tells Linux users the package names instead of failing silently.
- **Platform tiers (my call):**
  - **Must pass acceptance:** Windows, macOS, tvOS.
  - **Should work, tested as devices allow:** Android/Fire TV, Linux, iOS.

### 7.9 Build maker (owner's tool)

`python tools/make_build.py --profile <path to a Kodi home> --build <id> --version <x.y> --kodi 21`

1. Copy the allowlisted parts of the profile into a staging folder.
2. Detect binary addons and list them in `binary_addons`, instead of copying them.
3. Produce the settings overlay from `guisettings.xml` (non-default values minus the device denylist) and print it for review.
4. Scan every included settings file and settings DB against keepmap. **Refuse to build** if any credential field holds a value. Offer `--scrub` to blank them.
5. Write `build.json`, zip it, compute sha256/size, and output the catalog entry (or update `builds.json` in place).
6. Optionally `--publish`: create the GitHub Release asset with `gh` and commit `builds.json`.

The GitHub Action runs the same checks (steps 2–4 in check-only mode) on every build referenced by `builds.json`.

## 8. Constraints

- Free hosting only: GitHub Pages + Releases. Pages is about 100 GB/month and 1 GB per site.
- Builds must stay well under the 2 GB release-asset limit. Today's build is 53 MB and shrinks once binaries, thumbnails and DBs come out.
- No third-party Python dependencies inside the wizard beyond what Kodi ships, so it runs on every platform.
- The addon ID stays `plugin.program.vagval`, so existing users receive v2.

## 9. Left to the builder (decide, but prove on real devices)

- How addons that arrive by file copy end up **enabled** and still **receive updates from their repository**: JSON-RPC `Addons.SetAddonEnabled`, writing the Addons DB, or both. Kodi 19+ tracks each addon's origin repository, and manually copied addons may have none. Must be verified on Kodi 21 and 22.
- How "fresh install" gets a clean video/music library and texture cache when Kodi holds those database files open on Windows (e.g. clearing tables instead of deleting files).
- How binary addons are installed silently on first start (`InstallAddon` plus confirming its dialog, or another method).
- Exact allowlist and device-setting denylist contents. Start from §7.3 / §7.5, and grow them through the build check.
- UI implementation: plugin directory listings or custom windows. My call: plain directory listings plus dialogs, so it works with every skin.
- Download resume, and the backup format.

**Acceptance:** a Kodi 21 build zip, installed fresh on Windows 11, macOS and tvOS running Kodi 21.3, and a Kodi 20 build on Windows 11 running Kodi 20.5:
- plays a YouTube video (inputstream.adaptive)
- keeps the device's audio output
- keeps a pre-existing Trakt login
- shows the build's skin

And pulling the network cable mid-download leaves Kodi unchanged.

### 7.10 Rollout (my calls)

- v2 ships as one release: wizard **2.0.0**, plus **repository.vagval 1.5** (polling the Pages URL on `main`, not `raw.githubusercontent.com/.../master`), plus the first v2 builds under new release tags.
- The old `RELEASE/Build_21.x.zip` asset stays untouched for at least 6 months. Wizard 1.6 hard-codes that URL and wipes Kodi when a download fails, so removing it would hurt anyone who runs 1.6 before it auto-updates.
- No 1.7 interim release (owner: no partial fixes).

## 10. Calls I made that the owner hasn't confirmed

- Same addon ID, version 2.0.0, and the wizard ships in the same repo.
- Builds hosted as GitHub Release assets; catalog on Pages.
- Menu set in §7.4: Backup/Restore, Maintenance, startup update notice.
- Save-data defaults: logins + favourites + sources on, advancedsettings off.
- Automatic backup before every install, and it is a full rollback (addons + userdata, minus binaries and caches).
- Update mode: the build's files win; logins/favourites/sources restored afterwards; addons dropped by the new build version are removed.
- No access code to install builds (GkBuild has one).
- Platform tiers in §7.8: Windows/macOS/tvOS must pass; Android/Linux/iOS best-effort.
- TLS always verified, certifi fallback.
- Rollout in §7.10.
- Wizard declares `xbmc.python` 3.0.1, so Kodi 19 can't install it. Kodi 22 should work but isn't acceptance-tested until its final release.
- **Only the owner's builds for now.** The catalog still has a `builder` field per build, and the build check runs on any zip, so a GkBuild-style hub for friends' builds can be added later without a format change.
- **Testing:** the owner runs acceptance on their own devices. Each implementation slice ships with a short test checklist, and the wizard has a "copy log" action so failures can be diagnosed remotely.
- English UI first.

## 11. Owner answers (2026-10-20)

1. **Kodi versions:** the wizard must run on Kodi 20 and 21, and builds are for those. The repo's Kodi 18/19 plugins are kept only as an archive (out of scope here).
2. **Whose builds:** not answered. My call is in §10: owner-only for now, hub-ready format.
3. **Testing devices:** not answered. My call is in §10: the owner tests; checklists and log export support that.
