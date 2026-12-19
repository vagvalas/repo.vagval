# VagVal Hub — linking other developers' addons into repo.vagval

Date: 2026-12-19
Status: draft, waiting for the owner's approval
Background: `../../../../ADDON-RESEARCH-2026-12-19.md` (addon inventory, feed URLs, Kodi repository source analysis)

## 1. Intent

The owner wants repo.vagval to be the one place where their friends (and later anyone) find the good current Kodi addons: Umbrella, POV, the scrapers, the Greek channels and so on, not only the owner's own Seren fork and wizard. Updates must keep arriving from each addon's developer by themselves, through a GitHub workflow, the way the old `update_modules.yml` kept Seren fresh.

The owner's words: a "shortcut with an arrow" that points to the other developer's link, so we hold the entry and the developer holds the zip.

What success looks like:
- Someone who already has the owner's repo installed gets the hub through a normal update, with nothing new to install or type.
- They see the chosen addons, install any of them in one step, and get the developer's updates without anyone touching the repo.
- The owner adds or removes an addon by editing one line.

Users: about 3 people today (the owner and friends). The repo is public, so anyone with the URL can install it.

## 2. What the owner decided

- **Link, don't host.** For every addon whose developer publishes it, we keep only an entry that points to the developer's zip. We host no third-party code (DMCA).
- **Approach 1 (§5): our own index, zips downloaded from the developer.** A GitHub workflow keeps the index current.
- **Same repository addon, same URL** (2026-12-19). `repository.vagval` keeps its id and becomes the hub, renamed **"VagVal Hub"** (today "VagVal's repo" 1.4). Users keep adding `https://vagval.com/repo.vagval/` and installing `repository.vagval.zip`. Existing installs receive the hub by updating.
- **Our own forks** (Seren today, scrapers maybe later) keep the old submodule + `_repo_generator.py` path. That is unchanged by this design.
- **Fen 4** goes into the hub for every hub user, as a pointer to the newest zip in Tikipeter's own folder (2026-12-19). The owner decided this knowing the developer's README said "Personal use only". Their reasons: about 3 people will use the hub, and installing Fen by hand is a hassle. Nothing restricts the hub to those 3.
- Addons with closed source but a public feed (POV, Seriesly) can be linked, because we host nothing.

## 3. Goals

1. `repository.vagval` ("VagVal Hub") lists the chosen addons from many developers next to our own.
2. Kodi downloads each addon's zip **directly from its developer**. Our server holds only index text.
3. **A dead or broken developer never blocks anything else**: not the other hub addons, not the wizard, not Seren.
4. **We choose exactly what appears.** Only addons on our list plus what they need. No whole-feed imports.
5. Updates appear within about an hour of the developer releasing them, with no manual step.
6. Picking or dropping an addon from a developer who is already linked is one edit to one config file, and goes live automatically. Linking a **new developer** also needs a repository release (§6.5).
7. The hub never replaces an official Kodi addon (YouTube, `script.module.requests`, ...) with someone's fork.

## 4. Non-goals and anti-goals

**Non-goals** (separate projects, in this order):
- The new build.
- Improving scrapers.
- Kodi 18 and 19. They stay a frozen archive tier, as decided for wizard v2.
- Archiving dead addons (Fen Light 2.0.07 cleanup).

**Anti-goals** (failure even if it works):
- Wizard or Seren updates depending on any third-party server.
- The bot publishing a broken index, or writing anything outside `hub/`. In particular it must not release our own addons.
- Any third-party zip stored in our repo, Pages site or releases.
- A user silently getting a fork instead of an official addon, or a different developer's addon under the same id.
- The list growing with addons nobody picked.

## 5. Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| 0 | Our repository addon points straight at each developer's own `addons.xml` (one `<dir>` per developer) | Simplest. But in Kodi 21.3 and 22.0rc2, if **any one** dir's checksum or index can't be fetched, the whole repository addon stops refreshing (`Repository.cpp` 21.3, lines 257–291). One dead developer would freeze every update, the wizard's included, and we'd show their whole feed | Rejected |
| **1** | **Our own index per developer, zips from the developer.** Our workflow reads each developer's feed, keeps only our picks plus their dependencies, and writes our own `addons.xml`. Each hub `<dir>` has its `info`/`checksum` on vagval.com and its `datadir` on the developer's host | Kodi's refresh only ever reads our files, so a dead developer just makes their own addons fail to download until they're back. We filter, and we host no code. Cost: a workflow to build and maintain. And if a developer deletes an old zip before our next run, that addon can't be installed for up to an hour | **Chosen (owner)** |
| 2 | List each developer's repository addon inside ours (optionally a "pack" that installs them all) | Zero maintenance. But users see each developer's whole feed, it takes two steps, and we control nothing | Not chosen |
| 3 | Mirror zips via submodules (the old Seren way) | Full control, but we host the code (DMCA), and versions go stale when the bot breaks | Only for our own forks |

**Why approach 1 survives the Kodi bug:** Kodi's refresh (`FetchIfChanged`) reads only each dir's `checksum` and `info`, never a zip. The zip is resolved later, per addon, when that one addon is installed or updated. With every `info`/`checksum` on our host, the refresh never depends on a developer's server. (Verified in `xbmc/addons/Repository.cpp` at tag `21.3-Omega`.)

**Same addon or a separate hub addon** (decided by the owner: same):
- A separate `repository.vagval.hub` would isolate the wizard from any bad hub index. But every existing user would have to find and install it by hand.
- Keeping one addon means existing users get the hub by updating. The price:
  - The wizard's and Seren's updates share one refresh with the hub indexes. A malformed bot-written index would stop all of them until fixed. §6.6 guards against this.
  - Linking a new developer needs a repository release, which the bot doesn't do.

## 6. The design

### 6.1 Parts

| Part | What | Where |
|---|---|---|
| **Sources config** | Hand-edited list of developers and the addons we pick from each | `hub/sources.json` |
| **Hub tool** | `update`: reads the config and the developers' feeds, writes our indexes. `release`: regenerates `repository.vagval`'s addon.xml with one dir per source (run by hand, §6.5) | `tools/make_hub.py` |
| **Hub indexes** | One `addons.xml` + `addons.xml.md5` per developer per Kodi range. Written by `update` | `hub/<dir-name>/` on `main`, served at `https://vagval.com/repo.vagval/hub/<dir-name>/` |
| **Repository addon** | `repository.vagval`, renamed "VagVal Hub". Our own tier dirs stay first; one hub `<dir>` per (source, range) follows, with `info`/`checksum` at our indexes and `datadir` at the developer | `repo/repository.vagval/`, zipped by `_repo_generator.py` into the `repo` feed, plus the install zip at the site root |
| **Workflow** | Runs `update` hourly, commits only when something changed. **Writes only `hub/<dir-name>/` indexes** | `.github/workflows/hub.yml` |
| **Tests** | Offline tests with fixture feeds | `tests/test_hub.py` + `tests/fixtures/hub/` |

### 6.2 Sources config

One entry per developer. Two kinds:

- **feed**: the developer has a standard Kodi repository. The entry gives their `addons.xml` URL(s) and `datadir`(s) per Kodi range, copied from their repository addon.
- **folder**: the developer only puts zips in a folder (Fen 4). The entry gives the GitHub repo + folder to list, and the addon id. The tool picks the newest `<id>-<version>.zip`.

Per entry: the addon ids we **pick**. Dependencies are added automatically (§6.4). An optional **exclude** list blocks ids we never take from that source, e.g. Umbrella's own `plugin.video.youtube`.

A top-level **owners** map says which source supplies an id when more than one source has it, e.g. `script.module.resolveurl → smrzips`.

**Id guard (anti-goal 4).** The tool refuses, and reports, any hub id that:
- our own feeds (`repo/`, `matrix/`) already serve, or
- two sources offer without an `owners` entry.

An explicit per-id `override` in `sources.json` is the only way past the guard. The starting list uses none.

### 6.3 The starting list

Kodi 20, 21 and 22 only. Ranges come from each developer's own dirs, clipped to Kodi 20+.

| Source | Kind | Pick | Notes |
|---|---|---|---|
| Umbrella (`umbrellaplug.github.io`) | feed (nexus, omega dirs) | plugin.video.umbrella | exclude plugin.video.youtube |
| kodifitzwell | feed (own dir only) | plugin.video.pov | **Not** the second account (kodiyashimaru) their repository also trusts |
| CocoScrapers (`not-coco-joe`) | feed | script.module.cocoscrapers | |
| Prism (`Goldenfreddy0703/repository.prism`) | feed | plugin.video.prism | context.prism arrives as a dependency |
| jurialmunkey | feed (omega, piers dirs) | plugin.video.themoviedb.helper | |
| a4kSubtitles | feed (GitHub tag archives) | service.subtitles.a4ksubtitles | datadir uses the old `newt-sc` owner name, which works through GitHub's redirect |
| Jacktook (`Sam-Max`) | feed | plugin.video.jacktook | never their `script.module.requests` copy (§6.4 rule 1) |
| Otaku | feed | plugin.video.otaku | |
| Twilight0 (+ libs) | feed (`addons.xml.gz`) | plugin.video.alivegr, plugin.video.ert.gr, plugin.video.skai.gr, plugin.video.star.gr, plugin.video.antenna.gr, plugin.video.alphatv.gr, plugin.video.megatv.com, plugin.video.novasports.gr, plugin.audio.eradio.gr, service.subtitles.subtitles.gr | Link the feed; their source repos lag behind it |
| smrzips (Gujal00) | feed | (none picked) | owner of script.module.resolveurl |
| bugatsinho | feed | service.subtitles.greeksubs, plugin.video.cartoonsgr | never their stale repository.twilight0 / magicoGR entries |
| peno64 | feed (`repo/` + `matrix/`) | service.subtitles.opensubtitles_by_opensubtitles_dualsub | OpenSubtitles.org dual subs 5.x, works without a login (owner, 2026-12-19; replaces the .com 2.x variant, which needs a login); pysubs2 comes from their `matrix/` dir if needed |
| Seriesly (HermesGR) | feed | plugin.video.seriesly | proprietary: linked, never copied |
| Tikipeter | folder (`Tikipeter/Tikipeter.github.io`, `packages/`) | plugin.video.fen | owner's decision (§2) |

**Left out:**
- **Elementum.** Its setup turns on remote control, which undoes the Build_21 sanitize. Its repository is also a localhost proxy.
- **GKoBu.** It serves the same ids as Twilight0 and bugatsinho, with higher versions.
- **Rivulet.** It downloads a native engine on first start, which can't work on tvOS. Revisit later (my call).
- **Magneto.** Retired.
- **Fen Light+.** It reuses the id `plugin.video.fenlight`, which our `matrix` feed already serves (Tikipeter's 2.0.07). Linking it would silently switch those users to a different developer's fork (my call). The owner can add it later with an `override`.

### 6.4 Dependencies

For each picked addon, the tool walks `<requires>` recursively. For each dependency, for each Kodi range:

1. If Kodi's **official repository** for that range (`mirrors.kodi.tv/addons/{nexus,omega,piers}/addons.xml.gz`) has that id, **never take it from a third-party source**. Leave it to Kodi. If the official version is too old for the requirement, drop the addon that needs it from that range and report it. That way a developer's copy of requests, six, pil, youtube and so on can never replace the official one for every addon (goal 7).
2. Otherwise, if the **owners** map names a source, take it from there.
3. Otherwise, take it from the same source as the addon that needs it.
4. Otherwise, the addon can't be satisfied: drop it from that range's index and report it in the run summary.

`optional="true"` imports are not followed.

**Picks are different from dependencies** (my call). A pick is an explicit human choice, so it is listed even when Kodi's official repo also has that id. TMDb Helper and a4kSubtitles, for example, come from their own developers' repos, which carry newer versions. Kodi installs the higher version, and it is the same developer's addon, not a fork.

### 6.5 The repository addon (`repository.vagval`, "VagVal Hub")

- **Name** "VagVal Hub". Id, URL and install zip name stay the same.
- **Our own tier dirs come first.** They are the same as wizard-v2's 1.5: served from `https://vagval.com/repo.vagval/{repo,leia,matrix}/zips/`, not `raw.githubusercontent.com/.../master`.
- **Then one hub `<dir>` per (source, Kodi range)**, with:
  - `minversion`/`maxversion` as internal `xbmc.addon` versions. Kodi 22 RCs report `21.90.x`.
  - `<info>` and `<checksum>` pointing at `https://vagval.com/repo.vagval/hub/<dir-name>/addons.xml(.md5)`.
  - `<datadir>` set to the developer's datadir.
- **Folder sources:** each index entry carries a `<path>` (relative to the datadir) naming the exact zip, because the zip isn't at `<id>/<id>-<version>.zip`. Kodi 21.3 honours `<path>` from addons.xml metadata (`AddonInfoBuilder.cpp`, line 396).
- No `<hashes>`: the developers don't publish hash sidecars, and Kodi would refuse the download.
- **Releasing a new set of dirs is manual and owner-approved.** It's needed when a source is added or removed, or a range changes.
  1. `make_hub.py release` rewrites the addon.xml and bumps the version.
  2. The owner runs `_repo_generator.py`, reviews the diff, and refreshes the root `repository.vagval.zip`.
  3. Commit.

  The bot never does this, because `_repo_generator.py` rewrites every tier and would also publish any unreleased version bump on `main`. Before the release, the bot already writes the new source's index. It stays invisible until the release, and the run summary lists it as "not released yet".
- A `--base-url` option on `release` writes a local-test variant (e.g. `http://<mac-ip>:8000/`) for §6.7.

### 6.6 The run (hourly, `make_hub.py update`)

1. Load `hub/sources.json` and the official Kodi indexes.
2. For each source: fetch its feed(s), or list its folder through the GitHub API and read `addon.xml` from the newest zip. In CI this is reading metadata only; nothing is stored.
3. **Pick and resolve** (§6.4). Keep each `<addon>` element exactly as the developer published it (folder sources: from the zip's `addon.xml`, plus `<path>`).
4. **Check every zip URL** answers (HEAD/GET range). If the newest version's zip is missing, keep the previous entry while its zip still answers; otherwise drop the addon and report it.
5. **A source that fails** (timeout, 404, bad XML) keeps its last good index untouched. Never an empty index.
6. Write indexes canonically (stable order, so unchanged input gives byte-identical files) and their md5s. Nothing outside `hub/` is written.
7. **Validate before committing.** Every index must parse as XML Kodi accepts, with the `<addons>` root and an id and version on each `<addon>`. If any fails, discard that source's new index and keep the old one. The repository addon shares one refresh with the wizard, so a broken index must never be published.
8. Commit only if something changed, with a message listing what moved (e.g. `hub: plugin.video.prism 5.0.76 → 5.0.77`).
9. Write a run summary (Actions job summary): updated, held back, dropped, failing sources, not-yet-released sources.

### 6.7 How it ships

Nothing in the hub depends on wizard v2, and wizard v2 is still waiting on device tests. So the hub is built on a branch from `main` and can go live before v2 (my call).

**Version 1.5 is shared with wizard v2.**
- The hub release is `repository.vagval` **1.5**: wizard-v2's 1.5 own-tier dirs, plus the hub dirs and the new name.
- Existing 1.4 users update to it automatically. 1.4 is served from `raw.githubusercontent.com/.../master`, which still redirects.
- When wizard-v2 merges, it keeps `main`'s repository addon and needs no repository change of its own.
- For the generated `*/zips/addons.xml(.md5)` files, which both branches change, resolve by re-running `_repo_generator.py`, not by hand.

**The owner sees it working before anything is public** (owner's standing rule):
1. Run the tool locally. Serve the repo folder with `python3 -m http.server`. Install the `--base-url` variant in the owner's own Kodi.
2. Browse the hub. Install Umbrella + CocoScrapers, AliveGR and Fen. Check that each one updates. Check that the wizard and Seren still update from the same repository.
3. Break one source on purpose (point it at a dead URL). Confirm the rest still refresh and install, and so do the wizard and Seren.
4. Only after the owner's yes: push, merge to `main`, publish 1.5, enable the hourly schedule.

## 7. Constraints

- Free hosting only: GitHub Pages (about 100 GB/month, 1 GB site) and Actions. The indexes are a few hundred KB.
- Tool: Python standard library only. It must stay **Python 3.8-compatible**, because once wizard v2 merges, `wizard-ci.yml` runs every test under 3.8.
- Bot commits go to `main` (Pages serves `main`). Hourly, only on change. Prism alone releases several times a day, so expect a few bot commits daily.
- Kodi 20, 21 and 22 behaviour as verified in `Repository.cpp` 21.3 / 22.0rc2: md5 `<checksum>` is a change detector only (no content check without `verify=`), `.gz` indexes work, and `compressed`/`zip` attributes are ignored.

## 8. Security and legal notes

- Hub users trust each linked developer exactly as if they had installed that developer's repository. Kodi can't pin zip hashes without developer-side sidecars. The git history of `hub/` is the audit trail of every version that went out.
- Linking only kodifitzwell's own dir removes the second-account risk their repository carries.
- We host index text only (names, versions, URLs). That's lower DMCA exposure than hosting code, but not zero. Withdrawing the hub is a `release` with no hub dirs.

## 9. Left to the builder

- Exact `minversion`/`maxversion` values per range, from each developer's dirs.
- Version comparison for Kodi versions (`~beta`, `+matrix.1` and so on), and how "newest" is chosen in a folder.
- Network timeouts, retries, and caching the official indexes within a run.
- `sources.json` schema details, dir naming, commit message format.
- Whether the zip check runs every hour or only for changed entries (GitHub raw rate limits).
- Whether assets (icons/fanart) show in the hub browser for folder sources. Missing icons are acceptable.
- Whether the local-test variant keeps the real id (the owner reinstalls the public zip afterwards) or uses a test id.

## 10. Calls I made that the owner hasn't confirmed

- The bot **writes only `hub/` indexes**. Linking a new developer is a manual, owner-approved release (§6.5).
- Starting list in §6.3: Jacktook and Otaku in; **Fen Light+ and Rivulet out**.
- Id guard with an explicit `override` (§6.2).
- **Dependencies:** an id in Kodi's official repo is never taken from a third party. **Picks** are listed even if official has them (§6.4).
- Ships from `main` as `repository.vagval` 1.5, ahead of wizard v2, absorbing v2's URL change (§6.7).
- Hourly schedule, bot commits to `main`.

## 11. Owner answers (2026-12-19)

1. Approach 1, our own index with zips from the developers. Our forks keep the submodule path.
2. Fen 4 in the hub for everyone (about 3 users).
3. Same id and URL: `repository.vagval` becomes "VagVal Hub".
