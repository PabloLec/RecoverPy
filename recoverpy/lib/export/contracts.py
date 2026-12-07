"""Destination adapter contract (reference §15.7, §21.3)."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from recoverpy.lib.storage.errors import StorageError

_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{base}{n}" for base in ("COM", "LPT") for n in (*"123456789", "¹", "²", "³")}
)
_WINDOWS_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def is_portable_basename(name: str) -> bool:
    """True if `name` is a safe single component on POSIX and Windows."""
    if not name or name in (".", "..") or len(name) > 200:
        return False
    if _WINDOWS_FORBIDDEN.search(name) or name[-1] in " .":
        return False
    stem = name.split(".", 1)[0].rstrip(" ").upper()
    return stem not in _WINDOWS_RESERVED


@dataclass(frozen=True, slots=True)
class WriteReport:
    """What the adapter could confirm about one exclusive create + write.

    `collision` means the name already existed (nothing was created or
    overwritten). `path` is set only if the created file is still the entry
    at that path in the same parent directory after close.
    """

    created: bool
    written: int
    path: str | None
    error: StorageError | None = None
    collision: bool = False


Guard = Callable[[int | None], StorageError | None]
"""Called with the pinned parent directory descriptor (None when the
platform has none) just before the exclusive create, then again before the
first byte is written. A returned error stops the export at that point."""


def no_guard(_parent: int | None) -> StorageError | None:
    return None


class Destination(Protocol):
    """Creates one new regular file, never overwrites, never deletes.

    `name` must satisfy `is_portable_basename`; anything else is a
    programming error (ValueError).
    """

    def write_new(
        self,
        directory: str,
        name: str,
        data: bytes,
        cancelled: Callable[[], bool],
        guard: Guard = no_guard,
    ) -> WriteReport: ...
