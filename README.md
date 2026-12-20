# VAGVAL's REPO for KODI

This is my personal repo, free to use for all, and contains some mirrored addons which is EOL, and some updated by me like Seren for Python 2 Kodi's , <19.0 Kodi

## Feautures - Contents of repo

After a lot of trial and error this repo is refactored to fetch different version of addons based on <19.0 or >=19 Kodi Version.


Also every time the repository has an update it pushes it as "repository.vagval.zip" in the homeppage of this repository to always download the latest zip file, for someone to add it first time via url.

~~TODO: Update the Repository to support the <19.0 kodi.~~
TODO: Add a fanart and an icon pack for repo. blah...

## RELEASES = BUILDS
In releases i host the build that my Wizard uses to download and extract


## VagVal Hub

VagVal Hub is a Kodi addon list that points to addons from other developers.

### Install
1. In Kodi open File manager → Add source and enter `https://vagval.com/repo.vagval/`.
2. Go to Add-ons → Install from zip file and pick that source, then `repository.vagval.zip`.
3. Go to Install from repository → "VagVal Hub" and install what you want.
4. Updates arrive automatically once the hourly workflow is switched on (see "The `HUB_ENABLED` switch" below).

### What the hub is
The hub is only our own indexes under `hub/`. Kodi downloads each zip straight from its developer, so we host no third-party code.

Once the bot runs, don't hand-edit `hub/<dir>/addons.xml`: the next run rewrites it. Change `hub/sources.json` instead.

### Adding or removing an addon from a developer that is already linked
Edit that source's `pick` list in `hub/sources.json`. The hourly workflow publishes the change once `HUB_ENABLED` is on.

### `overrides` and `never` in `hub/sources.json`
- `overrides` lets the hub list an id that repository.vagval also serves. `plugin.video.fenlight` is there because `matrix/` still holds the orphan Fen Light 2.0.07, while the hub lists Fen Light+ from thejason40. Drop the override when that orphan is retired from `matrix/`.
- `never` lists ids the hub never lists, as a pick or as a dependency, whoever offers them: repository addons whose repos also serve piracy addons or YouTube forks, and piracy addons. Picking one is a config error. A repository addon is listed only when its own source picks it, never pulled in as a dependency.

### Linking a new developer
Add a source to `hub/sources.json`, then run by hand, from the repository root:

```
python tools/make_hub.py update --sources hub/sources.json --hub hub --repo-root .
python tools/make_hub.py release --sources hub/sources.json --addon repo/repository.vagval/addon.xml --version <next>
python _repo_generator.py
```

`update` comes first because `release` refuses to run until every hub dir has a valid `addons.xml` and `addons.xml.md5` under `hub/`. If one dir is missing, Kodi stops refreshing the whole repository, the wizard included.

Review the diff and commit. The bot never does this.

### Removing a developer
Remove the source from `hub/sources.json`, then run by hand, from the repository root:

```
python tools/make_hub.py update --sources hub/sources.json --hub hub --repo-root .
python tools/make_hub.py release --sources hub/sources.json --addon repo/repository.vagval/addon.xml --version <next>
python _repo_generator.py
```

`update` empties the old source's dirs (the summary lists them under "Released but not configured (emptied)"), and `release` then removes them from the repository addon. Review the diff and commit.

Leave the emptied `hub/<dir>` folders in place. A Kodi that still has the previous repository addon keeps reading them, and if one were missing it could not refresh the repository at all, so it would never get the new version.

### The `HUB_ENABLED` switch
The hourly job (`.github/workflows/hub.yml`) does nothing until the repository variable `HUB_ENABLED` is set to `true` (Settings → Secrets and variables → Actions → Variables).

### Merging `wizard-v2` later
`wizard-v2` also has a `repository.vagval` 1.5. When merging, keep main's (the hub's) `repo/repository.vagval/addon.xml`, `repo/zips/repository.vagval/repository.vagval-1.5.zip` and the root `repository.vagval.zip`. Then re-run `python _repo_generator.py` for the `*/zips/addons.xml(.md5)` files. The generator never overwrites an existing zip of the same version, which is why those zips must be taken from main explicitly.

Both branches also add a `.gitignore`, which gives an add/add conflict. Keep both sets of lines.
