# VAGVAL Wizard

The VAGVAL Wizard (`plugin.program.vagval`) installs VAGVAL builds on Kodi. It runs on Windows, macOS, Apple TV (tvOS), iOS, Linux and Android.

## What it does

- **Builds** lists the builds made for your Kodi version. Each shows its version, size, skin, preview and what's new. You pick one of two installs:
  - **Fresh install** replaces your addons and settings with the build's.
  - **Update (keep my stuff)** installs a newer version of the build you have. It removes only the addons that the new version dropped.
- **Every install is safe:**
  - The download is checked: the size and SHA-256 must match the build list.
  - The zip is checked before anything is changed.
  - An automatic backup is made first. If the install fails, the wizard puts the backup back.
- **Save data** chooses what survives any install. Logins, favourites and sources are kept by default; `advancedsettings.xml` is off by default.
- **Kodi closes when the install is done.** On its next start, the wizard's service finishes the setup:
  - It installs this device's own binary add-ons (inputstream, PVR clients and the like).
  - It enables the build's addons, switches to the build's skin, and puts back logins that couldn't be restored yet.
  - On Apple TV and iOS, you open Kodi again yourself.
- **Backup / Restore** makes a backup of your setup or restores one. A backup holds your addons and userdata, minus caches, thumbnails and binary add-ons.
- **Maintenance:**
  - Clears the cache, downloaded packages or thumbnails.
  - Shows or copies the Kodi log.
  - Finishes a build setup that didn't complete.
- **Update notice:** at most once a day, at Kodi start, a notification tells you when your build has a newer version.

## Kodi versions

| Kodi | Wizard | Builds |
|---|---|---|
| 20 Nexus | yes | yes |
| 21 Omega | yes | yes |
| 22 Piers | should work, not acceptance-tested | none yet |
| 19 Matrix and older | no (the wizard needs `xbmc.python` 3.0.1) | no |

The wizard needs only Kodi's own Python and `script.module.certifi`.

## How builds are made

Builds come from a reference Kodi profile, packaged by `tools/make_build.py` in the repository:

```
python3 tools/make_build.py --profile <Kodi home> --build main --version 2.0.0 --kodi 21 --name "Main" --publish
```

The tool:
- packages the profile as a build zip;
- leaves out binary add-ons, databases, thumbnails, caches, logs and device settings;
- refuses to package filled-in logins (`--scrub` strips them instead);
- adds the build to `builds/builds.json`.

`--publish` uploads the zip as a GitHub release asset and commits the build list. `tools/check_build.py` checks a build zip the same way the wizard does before it installs one.

The build list is `https://vagval.com/repo.vagval/builds/builds.json`. `builds/keepmap.json` says where each addon keeps its logins. The wizard ships a copy of it for when it is offline.

## License

GPL-3.0-only (see `LICENSE`).
