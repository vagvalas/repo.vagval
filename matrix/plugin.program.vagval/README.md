# VAGVAL Wizard

The VAGVAL Wizard (`plugin.program.vagval`) installs VAGVAL presets on Kodi 20 and 21 (22 should work). Pick a preset and untick what you don't want: video addons by category, the skin and language, Greek subtitles, Kodi settings and the owner's addon settings.

- Kodi 19 and older are not supported.
- Kodi installs every addon from its own repositories, so it works on any device.
- Apply a preset **On top**, with a **Smart reset** (keeps your logins) or with a **FULL reset**. A backup is made before any reset.
- A **DNS check** gives help for your device.
- Backup / Restore and Maintenance are in the home menu.
- Once a day, when Kodi starts, it tells you if the preset you installed has an update.
- When Kodi starts, and every 6 hours while it is open, it has Kodi look for addon updates. Kodi does about the same by itself while its official repository is on; without it, Kodi looks once a day. Turn the wizard's check off in Maintenance or in the wizard's settings; that does not stop Kodi's own. It never checks when Kodi is set to never check for updates.
- English and Greek. No telemetry.

The wizard needs only Kodi's own Python and `script.module.certifi`. How presets are made: see the repository README.

## License

GPL-3.0-only (see `LICENSE`).
