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


class Watcher(xbmc.Monitor):
    def __init__(self):
        xbmc.Monitor.__init__(self)
        self.changed = False

    def onSettingsChanged(self):
        self.changed = True


def tick(watcher):
    changed, watcher.changed = watcher.changed, False
    try:
        guidectl.refresh(kodi.Context(), settings_changed=changed)
    except Exception as err:  # noqa: BLE001 - a service must never die on a provider error
        kodi.log("guide refresh failed: %s: %s" % (type(err).__name__, err), xbmc.LOGWARNING)


def run():
    watcher = Watcher()
    if watcher.waitForAbort(START_DELAY):
        return
    last_check = 0.0
    while not watcher.abortRequested():
        if watcher.changed or time.time() - last_check > 15 * 60:
            last_check = time.time()
            tick(watcher)
        if watcher.waitForAbort(TICK):
            break


if __name__ == "__main__":
    run()
