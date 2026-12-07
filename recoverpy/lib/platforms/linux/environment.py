"""Linux environment advice (privilege hint only, never an access gate)."""

from __future__ import annotations

from recoverpy.lib.platforms.posix import is_effective_root


def is_elevated() -> bool | None:
    return is_effective_root()
