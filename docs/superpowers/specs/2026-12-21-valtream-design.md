# Val TV (`plugin.video.valtream`): design

Date: 2026-12-21. The owner approved the approach on 2026-12-21. They picked the id and name, and
asked for the Kodi TV guide too.

## Intent

This is the owner's first own video addon, for the Greek friends who use repository.vagval on
Android TV, Fire TV, Windows, macOS, Apple TV and LibreELEC. A user who already pays an IPTV
provider for an Xtream Codes account types in the server, username and password. They then watch
that subscription in Kodi:
- live channels by category;
- movies and series, if the provider has them;
- catch-up, where the provider keeps an archive;
- the channels in Kodi's own TV guide.

**Success:** a friend sets it up once with the remote, then finds the Greek channels and the guide
without editing long URLs.

## Goals
- Work on Kodi 20, 21 and 22 (Python 3.8 syntax, stdlib plus Kodi's modules only), on every
  platform.
- Screens: Live TV, Movies, Series, Catch-up, Search, TV guide, Account.
- Set up a pvr.iptvsimple instance so the channels appear in Kodi's TV section, guide included.
- Greek and English UI.

## Non-goals (v1)
- Recordings, multiple accounts/profiles, TMDb/Trakt metadata, parental PIN.
- Filtering the provider's XMLTV file.
- Kodi 19 support for the guide (needs PVR instance settings, Kodi 20+). The plugin part still
  runs on 19.

## Anti-goals (a failure even if it works)
- Shipping any provider URL, playlist, channel list or credentials.
- A password, or a stream URL with credentials in it, in Kodi's log, a cache key, a plugin://
  URL or a Kodi favourite.
- Telemetry or self-updating. Updates come only from repository.vagval.
- Hammering the provider. HEAD/content lookups count as connections on many panels.

## Approaches considered
1. **Plugin only:** browse and play in the addon. Same on all Kodi versions, but no guide grid.
2. **pvr.iptvsimple only:** native Xtream login exists only on Kodi 22 (v22.7.0+). On Kodi 21
   the user must type `get.php`/`xmltv.php` URLs. No series structure.
3. **Plugin plus automatic iptvsimple setup (chosen):** the owner wants both the browsing and
   the guide. This one is more fragile, because we write another addon's settings, so that part
   is isolated and easy to undo.

Prior-art check (open-source Xtream addons: licence, telemetry, self-updaters):
side-session notes `xtream-addon-research-2026-12-21.md`.

## Design

### Layout (`matrix/plugin.video.valtream/`)
```
addon.xml  default.py  service.py  LICENSE (GPL-3.0)  README.md
resources/settings.xml  resources/icon.png  resources/fanart.jpg
resources/language/resource.language.{en_gb,el_gr}/strings.po
resources/lib/valtream/
  xtream.py    pure: server URL normalising, API client (injected fetch), stream URL builders,
               redaction, response parsing
  catalog.py   pure: category filter + adult detection, search
  epg.py       pure: EPG decoding (base64), day grouping, catch-up (timeshift) URLs
  cache.py     pure: JSON file cache with TTL (path + clock injected)
  views.py     pure: turns API data into item descriptions (label, art, info, route, playable)
  guide.py     pure: M3U for iptvsimple, iptvsimple instance-settings XML, instance-file choice
  kodi.py      thin glue: settings, ListItems, xbmcplugin, dialogs, JSON-RPC
  router.py    parses plugin:// params and dispatches
```
Tests live in the repo-root `tests/test_valtream_*.py`, so they are not zipped. A fake Xtream
server (`tests/valtream_fake_server.py`) serves canned JSON, XMLTV and tiny ffmpeg-made clips,
for tests and the local demo.

### Xtream API used
- `player_api.php?username&password`: account check (`user_info.auth`, status, expiry,
  connections, `server_info.timezone`).
- Live: `get_live_categories`, `get_live_streams[&category_id]`.
- Movies: `get_vod_categories`, `get_vod_streams[&category_id]`, `get_vod_info&vod_id`.
- Series: `get_series_categories`, `get_series[&category_id]`, `get_series_info&series_id`
  (episodes as a dict by season, or as a list).
- EPG: `get_short_epg&stream_id&limit`, `get_simple_data_table&stream_id`.
- Play URLs:
  - live: `/live/U/P/ID.ts|m3u8`
  - movie: `/movie/U/P/ID.EXT`
  - episode: `/series/U/P/ID.EXT`
  - catch-up: `/timeshift/U/P/MINUTES/YYYY-MM-DD:HH-MM/ID.ts`, where the start is taken from
    the listing's server-local `start` string.
- Requests ask for gzip, send a configurable User-Agent (default: Kodi's), and time out after
  20 s by default.

### Credentials
- Stored in the addon's own Kodi settings (`userdata/addon_data/plugin.video.valtream/`).
  Kodi has no vault; this is how every Kodi addon stores logins. The password control is hidden.
- The server field also accepts a pasted `get.php?username=..&password=..` link: user and
  password are taken from it when their fields are empty.
- plugin:// URLs carry only ids and the container extension. The stream URL is built at play
  time from settings, so Kodi favourites and resume points hold no credentials.
- Every log line passes through `redact()`. Cache keys use a hash of server + username, never the
  password.

### Screens
- **Main menu**, without credentials: "Enter your details" (opens settings) and Settings.
- **Main menu**, with credentials: Live TV, Movies, Series, Catch-up, Search, TV guide, Account,
  Settings.
- **Live TV** → categories → channels (playable).
  - "Now playing" comes from `get_short_epg`: at most 6 parallel requests, cached 15 min, only
    for categories with at most 150 channels. It can be switched off.
  - Context menu: Programme / Catch-up.
- **Catch-up** → channels with `tv_archive=1` → days (Today, Yesterday, …) → past programmes
  (playable).
- **Movies** → categories → movies (playable, poster, rating, year).
- **Series** → categories → series → seasons → episodes (playable).
- **Search** → Live / Movies / Series → keyboard → matches. Client-side, over the cached full
  lists.
- **Account:** status, expiry date, active/max connections, server time zone.
- **Category filter:** comma-separated words (e.g. `GR, Greek`) keep only matching categories,
  case-insensitive. Empty = all. Adult categories are hidden by default, matched by a word list
  in category names.
- Playback: `setResolvedUrl`, with content lookup off (no HEAD requests) and MIME type hints.
  A custom User-Agent is appended as `|User-Agent=`.

### Cache
JSON files in the addon profile, `cache/<account-hash>/<action-key>.json`.

| Data | TTL |
|---|---|
| Categories and lists | 6 h |
| Movie and series info | 24 h |
| Short EPG | 15 min |

Settings has a "Clear cache" action. A corrupt or old file is a cache miss.

### TV guide (pvr.iptvsimple)
- Settings has **Turn on TV guide** and **Turn off TV guide** buttons; the main-menu item shows
  the guide's status.
- Turning it on:
  1. Check Kodi ≥ 20 and pvr.iptvsimple (JSON-RPC `Addons.GetAddonDetails`). If it is
     missing, `InstallAddon(pvr.iptvsimple)`; Kodi asks the user.
  2. Write `addon_data/plugin.video.valtream/guide/valtv.m3u`:
     - channels after the category filter and adult hiding;
     - attributes `tvg-id` = `epg_channel_id`, `tvg-name`, `tvg-logo`, `group-title`;
     - `catchup="xc" catchup-days="N"` on archive channels;
     - direct `/live/` URLs.
  3. Disable pvr.iptvsimple, then write `addon_data/pvr.iptvsimple/instance-settings-N.xml`.
     - Instance named "Val TV". N is our recorded instance if its file still carries that name,
       otherwise the next free number.
     - `m3uPathType=0`, `m3uPath` = our M3U, `m3uRefreshMode=1` (60 min).
     - `epgPathType=1`, `epgUrl` = provider `xmltv.php`.
     - `catchupEnabled=true`.
  4. Re-enable pvr.iptvsimple, and record the instance in `guide/state.json`.
- The service (`xbmc.service`, start=login):
  - rewrites the M3U at startup (after 60 s) and every 12 h while the guide is on;
  - re-applies the instance when the login or stream format settings change;
  - rewrites the M3U and restarts iptvsimple when the category filter changes.
- Turning it off deletes our instance file only (with iptvsimple disabled), then re-enables
  iptvsimple.
- Known exposure: Kodi's player logs the stream URL it opens. `CURL::GetRedacted` masks only
  `user:pass@`, not the `/live/U/P/` path, so playback puts credentials in kodi.log. Xtream
  has no header login, so this cannot be avoided; the README tells users.
- Known exposure: iptvsimple keeps the `xmltv.php` URL (with credentials) in its settings and may
  log it. Our M3U file holds stream URLs with credentials. Both stay on the device, like the
  addon's own settings.

### Version and packaging
- `1.0.0`, `xbmc.python 3.0.0`, no other imports.
- `_repo_generator.py matrix` zips it. A release happens only after the owner's device test and
  their yes.

## Left to the builder
String ids, icon art, exact adult word list, thread pool details, test layout.

## Review follow-ups (2026-12-21)
Fixed after the branch review:
- the service retries a failed refresh and notices a login change by fingerprint;
- a 2 s settle after disabling iptvsimple;
- turning the guide off finds our instance by name when state.json is gone;
- empty lists are not cached;
- "now playing" has a 4 s per-call timeout and an 8 s overall deadline;
- zlib errors and malformed addresses are handled;
- re-applying keeps the user's own iptvsimple settings;
- a lock file between plugin and service, with unique temp names;
- turning the guide off re-enables iptvsimple only if it was enabled;
- a forced refresh at every Kodi start;
- the main menu shows the guide state.

Left as is:
- "Catch-up" from a Home-screen widget (Container.Update works inside the addon, which is
  where the item lives).
- Kodi 19 → 20 upgrades whose legacy iptvsimple `settings.xml` was never migrated (rare;
  verify on a device if it comes up).
