"""VAGVAL Wizard: the service Kodi starts at login. It finishes a pending install, checks for an update once a day,
and exits. Everything happens in vagval.kodi.router."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "lib"))

from vagval.kodi import router  # noqa: E402  (needs the path above)

router.service_main()
