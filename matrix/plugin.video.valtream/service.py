# -*- coding: utf-8 -*-
"""Keeps the TV guide's channel list fresh. Does nothing while the guide is off."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "lib"))

import xbmc  # noqa: E402

from valtream import guidectl, kodi  # noqa: E402

START_DELAY = 60
TICK = 30
CHECK_EVERY = 15 * 60
RETRY_AFTER = 2 * 60


class Watcher(xbmc.Monitor):
    def __init__(self):
        xbmc.Monitor.__init__(self)
        self.changed = False

    def onSettingsChanged(self):
        self.changed = True


def tick(pending, force):
    """One refresh. Returns True/False when done, None when it must be tried again."""
    try:
        return guidectl.refresh(kodi.Context(), settings_changed=pending, force=force)
    except Exception as err:  # noqa: BLE001 - a service must never die on a provider error
        kodi.log("guide refresh failed: %s: %s" % (type(err).__name__, err), xbmc.LOGWARNING)
        return None


def run():
    watcher = Watcher()
    if watcher.waitForAbort(START_DELAY):
        return
    pending, force = False, True  # force: rewrite the channel list once per Kodi start
    next_check = 0.0
    while not watcher.abortRequested():
        if watcher.changed:
            watcher.changed, pending, next_check = False, True, 0.0
        if time.time() >= next_check:
            result = tick(pending, force)
            if result is None:  # provider down or files busy: keep what is pending
                next_check = time.time() + RETRY_AFTER
            else:
                pending = force = False
                next_check = time.time() + CHECK_EVERY
        if watcher.waitForAbort(TICK):
            break


if __name__ == "__main__":
    run()
