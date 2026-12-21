# Val TV 1.2.0: profiles (design)

Date: 2026-12-21. The owner approved this the same day ("ναι go").

## Intent
One Kodi box serves a family (dad, mom, son). Each person gets a profile, like Netflix:
- their own provider login (or the family's shared one);
- their own lists and views;
- an optional PIN.

## Behaviour
- **Picker:**
  - Up to 9 profiles.
  - With 2 or more, opening Val TV shows "Who's watching?": the profiles, "+ New profile" and
    "Manage profiles".
  - With one profile and no PIN, Val TV opens straight to the main menu.
  - The main menu has "Profile: <name>", which leads back to the picker.
- **A profile holds:**
  - its name;
  - its server, username and password (the server field also accepts a pasted
    `get.php?username=..&password=..` link);
  - the stream format (TS/HLS);
  - the category filter and "hide adult categories" (on by default);
  - an optional 4-digit PIN.
- **Per profile:** lists (`profiles/<id>/lists.json`) and views (`profiles/<id>/views.json`). The
  list cache stays per provider account, so profiles that share an account also share its
  cache.
- **New profile:** a short sequence of dialogs:
  1. name;
  2. "Same provider as: <profile>" or "New login" (server, username, password);
  3. a login test (saving anyway is allowed);
  4. optional PIN, entered twice.
- **PIN:**
  - Asked when a locked profile is chosen, and before editing or deleting it.
  - Once entered, the profile stays unlocked until Kodi restarts. The unlocked ids are kept in
    a Home window property.
  - Stored as salted PBKDF2-SHA256 (20,000 rounds), never in plain text.
  - A forgotten PIN means deleting the add-on's data. This is documented.
- **Active profile:**
  - It is the Home window property `valtream.profile`.
  - Deep links such as favourites, widgets and the TV guide's catch-up use the last used
    profile, after a PIN check if that profile has one.
  - Choosing a profile records it as "last used".
- **Migration from 1.1.x:**
  - On first start, if no profiles exist and the old settings hold a login, it becomes profile
    1, named after the username. Its format, filter and adult setting are carried over.
  - The lists file of that account and views.json move into `profiles/1/`.
  - The old settings are then cleared, so the password is stored only once. Those settings stay
    defined (hidden) in settings.xml so they can be read and cleared.
- **Settings dialog:** the Account category becomes a "Manage profiles" button. The filter and
  adult switch move into the profile. Global settings stay: now playing, views, TV guide,
  User-Agent, timeout, cache.
- **TV guide:**
  - It belongs to the profile that turned it on; `guide/state.json` holds `profile`. The menu
    shows "TV guide: on (<name>)".
  - The service refreshes it with that profile's data.
  - List changes and profile edits apply to the guide only when made in that profile.
  - Deleting that profile turns the guide off.

## Not in scope
Per-profile watched state (Kodi keeps one per plugin URL), profile avatars, an admin role.
