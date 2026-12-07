"""Variation points of the storage layer (reference §25.3, §32.2).

Protocols exist only where implementations really differ: native transports
and backends per platform, and the reader consumed by search and export.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from recoverpy.lib.storage.geometry import View
from recoverpy.lib.storage.models import (
    DiscoveryReport,
    HealthState,
    Observation,
    OpenedInfo,
    SourceDescriptor,
    SourceKind,
)
from recoverpy.lib.storage.topology import Proof

Checkpoint = Callable[[], None]
"""Called between native transfers; raises to cancel (never blocks)."""


def no_checkpoint() -> None:
    return None


class NativeTransport(Protocol):
    """Read-only access to one opened native handle.

    There is no write, purge, retry or reopen method. `read_native` reads
    [offset, offset + length) of the parent object and may return fewer bytes
    only for ordinary files. `close` is called exactly once by the owner.
    """

    def read_native(self, offset: int, length: int) -> bytes: ...

    def observe(self) -> Observation: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class OpenedTransport:
    """What a backend hands over on a successful open; ownership of
    `transport` moves to the receiver exactly once."""

    transport: NativeTransport
    kind: SourceKind
    view: View
    display_block_size: int
    baseline: Observation
    logical_sector_size: int | None = None
    physical_sector_size: int | None = None


class StorageBackend(Protocol):
    """Platform adapter: discovery and read-only open. Never opens for writing.

    On failure `open` releases everything it acquired and raises
    `StorageError`; on success it transfers the transport.
    """

    name: str

    def discover(self, generation: int) -> DiscoveryReport: ...

    def open(self, descriptor: SourceDescriptor) -> OpenedTransport: ...


class TopologyProbe(Protocol):
    """Observes whether a pinned destination directory shares storage with a
    raw source of this platform (reference §15.2). Never opens the source."""

    def prove(
        self, source: tuple[int, ...], directory_fd: int, context: tuple[object, ...]
    ) -> Proof: ...


class PathDescriber(Protocol):
    """Backend able to describe a user-designated path (image files)."""

    def describe(self, path: str, generation: int) -> SourceDescriptor: ...


class Reader(Protocol):
    """Positional reads relative to an opened source view, in bytes.

    `read_at` clips at the end of the source (empty at `offset == size`);
    `read_exact` returns exactly `length` bytes or raises before any I/O when
    the range does not fit. Neither ever pads or invents data.
    """

    @property
    def info(self) -> OpenedInfo: ...

    def read_at(
        self, offset: int, length: int, checkpoint: Checkpoint = no_checkpoint
    ) -> bytes: ...

    def read_exact(
        self, offset: int, length: int, checkpoint: Checkpoint = no_checkpoint
    ) -> bytes: ...


class SourceSession(Reader, Protocol):
    """An opened source as seen by search: reads plus media health."""

    @property
    def health(self) -> HealthState: ...

    def check_health(self) -> HealthState: ...
