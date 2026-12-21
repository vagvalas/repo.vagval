# Val TV (`plugin.video.valtream`)

A Kodi video addon for your own Xtream Codes IPTV subscription. It ships no channels, playlists,
providers or credentials: you bring your own.

## Setup
1. Install it from repository.vagval.
2. Open **Val TV → Add a profile**. Type a name, then your provider's details:
   - **Server address**, e.g. `http://example.com:8080`. You can also paste your provider's whole
     `get.php?username=…&password=…` link: the username and password are taken from it.
   - **Username** and **Password**.
3. Optional: a 4-digit PIN for the profile.

## Profiles
- Up to 9 profiles, e.g. dad, mom and son. With two or more, Val TV opens with "Who's watching?".
  **Profile: <name>** in the main menu switches.
- **Each profile has its own:**
  - provider login; a new profile can use "Same provider as…" instead of typing the details
    again;
  - stream format, category filter (e.g. `GR, Greek`) and "hide adult categories" (on by
    default);
  - lists and views.
- **PIN:** asked when the profile is chosen and before it is changed or deleted, once each
  time Val TV is opened. It is stored as a salted hash. A forgotten PIN can only be cleared by
  deleting the folder `userdata/addon_data/plugin.video.valtream`: all profiles, lists and
  views then start again from scratch.
- **The TV guide** is Kodi's own and has no PIN: anyone on this Kodi sees the channels of the
  profile that turned it on.
- **Managing:** from the picker, or Settings → Profiles → **Manage profiles**.
- **Upgrading from 1.1:** your login, lists and views become the first profile.

## What it does
- **My channels, My movies, My series** at the top of the main menu:
  - your own lists, starting with "Favourites"; **New list**, and Rename/Delete in a list's
    menu;
  - **Add to list…** in the menu of every channel, movie and series (long press OK or right
    click);
  - inside a list, Remove, Move up and Move down.
  - Lists are kept on the device, for each profile.
- **Views:** Settings → Display → **Set up views** lists each kind of screen with its view.
  Open one, pick a view in the skin's side menu (View options), then press the first item,
  "Pick a view… press here to keep it". For example, List for categories (countries, years)
  and Thumbnail for the channels and movies inside them. Views are kept per skin and per profile;
  **Reset saved views** forgets them.
- **Live TV** by category, with what's on now. A channel's context menu has its **Programme**
  and, where the provider keeps an archive, **Catch-up**.
- **Movies** and **Series** (seasons → episodes), including **Recently added**.
- **Catch-up:** channels with an archive → days → past shows.
- **Search** across live channels, movies and series.
- **TV guide:** puts your channels in Kodi's TV section and guide through PVR IPTV Simple Client.
  It needs Kodi 20 or newer.
  - Turn it on from the main menu or from **Settings → TV guide**. Val TV installs PVR IPTV
    Simple Client if needed and adds an instance called "Val TV".
  - It leaves any other IPTV Simple instances alone.
  - The guide shows the channels of the profile that turned it on.
  - The channel list follows your category filter and is refreshed every 12 hours.
  - Your channel lists become channel groups in the guide, including channels whose category
    the filter hides. A list change shows up within the hour, or at once with **Update TV
    guide now**.
  - **Turn off TV guide** removes only the Val TV instance.
- **Account:** status, expiry date and connections.

## Privacy
- Logins are stored only on this device, in Val TV's data folder (`profiles.json`).
- Val TV never writes your password or stream URLs with credentials to the Kodi log. Kodi
  favourites and resume points hold only stream ids.
- When the TV guide is on, two files hold URLs with your login, like any IPTV Simple
  configuration:
  - the guide's channel file, `addon_data/plugin.video.valtream/guide/valtv.m3u`;
  - IPTV Simple's own settings.
- Kodi itself writes the address of whatever it plays to its log. Xtream Codes puts the
  username and password in that address, so a Kodi log from a playback session contains them.
  No Xtream addon can avoid this. Check a log before you share it.
- There is no telemetry.

## Development
- The logic lives in `resources/lib/valtream/`. Everything except `kodi.py`, `router.py` and
  `guidectl.py` is plain Python.
- Tests are in the repository's `tests/test_valtream_*.py`. They run against Kodi stubs and a
  fake Xtream server, `tests/valtream_fake_server.py`.

```
python -m pytest tests/test_valtream_*.py -q
python tests/valtream_fake_server.py --port 8899 --user demo --password demo --media /tmp/valtv-clips
```

Licence: GPL-3.0-or-later.
