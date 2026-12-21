# Val TV 1.1.0: my lists and saved views (design)

Date: 2026-12-21. The owner asked for this after 1.0.0 and approved the outline the same day.
They want the channel lists in the TV guide too.

## Intent
- Users keep their own lists of channels, movies and series, with quick access from the front
  menu.
- Every kind of screen opens in the skin view the user picked once. This is how other video
  addons behave.

## Lists
- **Front menu:** "My channels", "My movies" and "My series" sit at the top of the main menu.
- **Inside each:**
  - the user's lists, each with its item count;
  - "New list…".
  - Each kind starts with one list, "Favourites", created the first time the user opens it.
- **List context menu:** Rename, Delete (with a confirmation).
- **Item context menu:** every channel, movie and series item (categories, search, recently
  added, lists) has "Add to list…".
  - The select dialog shows the lists of that kind plus "New list…".
  - Adding an item that is already in the list only says so.
- **Inside a list:** the items render like the normal screens: now playing for channels,
  playable movies, series folders. Extra context entries: Remove from list, Move up, Move down.
- **Storage:** `addon_data/plugin.video.valtream/lists/<account_key>.json`.
  - There is one file per account, because stream ids belong to a provider account. Switching
    accounts hides the other account's lists without deleting them.
  - Each list item is a snapshot of the item's normalised data (id, name, icon…). A list
    therefore opens without fetching the provider's whole catalogue.
  - The file holds no credentials. Writes are atomic.
- **TV guide:**
  - Each channel list becomes a channel group in iptvsimple, through extra `;`-separated
    `group-title` values.
  - Channels in a list are included even when the category filter hides their category.
  - A list change rewrites the M3U without restarting iptvsimple: iptvsimple re-reads it within
    the hour. "Update TV guide now" applies it at once.

## Saved views
- **Screen kinds:** menu, categories, channels, movies, tvshows, seasons, episodes, programmes.
- **Saving:** every listing's items carry "Keep this view here". The action waits for the context
  menu to close, then reads the focused control id of the current window (the view's control
  id) and stores it in `addon_data/.../views.json` as `{skin_id: {kind: id}}`. A notification
  says which view was kept and for which kind of screen.
- **Applying:**
  - After `endOfDirectory`, if a view is stored for (current skin, kind), wait up to about 2 s
    for `Container.FolderPath` to become this listing's URL.
  - Then run `Container.SetViewMode(id)`.
- **Resetting:** Settings → Advanced → "Reset saved views".

## Changelog
- From 1.1.0, `changelog.txt` in the addon folder plus `<news>` in addon.xml.

## Not in scope
- Syncing lists between devices.
- Episode-level lists.
- Importing Kodi favourites.

## Review follow-ups (2026-12-21)
- **Views:**
  - A kept view is applied only in a media window, once `Container.FolderPath` equals this
    listing's URL. That rules out widgets and folders the user went back to; Kodi saves views
    per folder, so a wrong switch would stick.
  - "Keep this view" works only from one of our listings in a media window.
  - views.json is type-checked and written atomically.
  - Reset stops applying kept views. Kodi's per-folder memory of screens already visited stays,
    and the help text says so.
- **Lists:**
  - Ids are never reused (a `next` counter per kind).
  - Reading never writes; the default list is saved on its first change.
  - Every change re-reads the file first.
  - A newer file version is read-only, unknown keys are kept, and bad items are dropped
    without dropping their list.
- **Guide groups:**
  - A hidden category's name is never used as a group.
  - Group names are de-duplicated, ignoring case.
  - List changes re-check the guide state inside the lock. When the files are busy, a
    `lists-changed` flag lets the service apply the change on its next round.
- **Speed:** list actions refresh the screen before touching the guide. Channel search skips
  now-playing.
