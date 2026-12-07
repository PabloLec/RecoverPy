"""macOS environment advice (privilege hint only, never an access gate).

Root does not imply access on macOS: TCC/Full Disk Access and system policy
may still refuse a source. Only the actual open decides.
"""

from __future__ import annotations

from recoverpy.lib.platforms.posix import is_effective_root


def is_elevated() -> bool | None:
    return is_effective_root()
