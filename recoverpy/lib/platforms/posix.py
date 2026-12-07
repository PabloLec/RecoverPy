"""Primitives shared by the Linux and Darwin adapters only."""

from __future__ import annotations

import os


def effective_uid() -> int | None:
    """Effective user ID, or None when the platform does not expose one."""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return None
    return int(geteuid())


def is_effective_root() -> bool | None:
    uid = effective_uid()
    return None if uid is None else uid == 0
