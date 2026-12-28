"""Folders offered as shortcuts when choosing a file or a destination.

The home folder, the root and the usual mount folders (the drives on Windows),
so that a USB stick or a second disk is easy to reach.
"""

from __future__ import annotations

import os
from pathlib import Path


def candidates(platform: str, home: str, user: str | None) -> list[str]:
    """Folders worth a shortcut, most useful first; existence is not checked."""
    if platform == "win32":
        listdrives = getattr(os, "listdrives", None)  # Python 3.12+
        drives = list(listdrives()) if listdrives is not None else []
        return [home, *drives]
    if platform == "darwin":
        return [home, "/", "/Volumes"]
    mounts = [f"/run/media/{user}", f"/media/{user}"] if user else []
    return [home, "/", *mounts, "/media", "/mnt"]


def existing(platform: str) -> list[str]:
    """The candidates of the current user that exist now. May block on a slow
    disk: never call it from the interface thread.

    Reading a disk takes `sudo`: the home folder and the USB sticks are then
    those of the user who called it, not of root."""
    caller = os.environ.get("SUDO_USER")
    user = caller or os.environ.get("USER") or os.environ.get("LOGNAME")
    homes = [os.path.expanduser(f"~{caller}")] if caller else []
    return [
        path
        for path in dict.fromkeys([*homes, *candidates(platform, str(Path.home()), user)])
        if os.path.isdir(path)
    ]
