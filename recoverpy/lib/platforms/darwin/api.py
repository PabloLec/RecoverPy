"""The Darwin surface used by the macOS adapters, as a narrow protocol.

`DarwinNative` (ctypes over IOKit, CoreFoundation and libSystem, loaded only
on macOS) implements it; tests use fakes. Every method is read-only: no
user client, no Disk Arbitration mutation, no mount call, no subprocess.
Failures raise `NativeError` (an OSError carrying the kern_return_t or
errno read right after the failing call) or `wire.Malformed`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from recoverpy.lib.platforms.darwin.wire import Collection, Mount

MAX_ANCESTRY = 256  # registry entries visited per proof


class NativeError(OSError):
    """A failed Darwin call; `code` is a kern_return_t or an errno."""

    def __init__(self, code: int, operation: str) -> None:
        super().__init__(code, operation)
        self.code = code
        self.operation = operation


@dataclass(frozen=True, slots=True)
class Media:
    """One published IOMedia object (a BSD node exists for it)."""

    registry_id: int
    bsd: str
    size: int | None
    block: int | None
    whole: bool | None
    leaf: bool | None
    writable: bool | None
    removable: bool | None
    content: str | None


@dataclass(frozen=True, slots=True)
class Entry:
    """One IOService-plane registry entry seen while walking providers."""

    registry_id: int
    class_name: str
    media: bool  # conforms to IOMedia
    whole: bool | None
    parents: tuple[int, ...]
    complete: bool  # the parent iterator ended valid


@dataclass(frozen=True, slots=True)
class Ancestry:
    """Provider closure of some roots, from one walk (never merged)."""

    entries: dict[int, Entry]
    complete: bool  # no budget hit, every root found


class Native(Protocol):
    def media(self) -> Collection[Media]:
        """All published IOMedia objects (§18.2 iterator rules)."""
        ...

    def lookup(self, bsd: str) -> Media | None:
        """The IOMedia currently published under `bsd`, if any."""
        ...

    def ancestry(self, roots: tuple[int, ...]) -> Ancestry:
        """Providers of the registry entries `roots`, up to the registry root."""
        ...

    def mounts(self) -> tuple[Mount, ...]:
        """Mounted filesystems (getfsstat, MNT_NOWAIT)."""
        ...

    def fstatfs(self, fd: int) -> Mount:
        """Filesystem holding the object of an opened descriptor."""
        ...
