"""Storage domain models (reference §3.2, §25.3, §30.2).

A *source* is a linear readable byte space [0, size) with its own offset
origin. Its descriptor (what discovery or the user designated) is distinct
from an opened session (what a verified handle actually exposes).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from recoverpy.lib.storage.errors import StorageError
from recoverpy.lib.storage.geometry import View

DEFAULT_IMAGE_BLOCK_SIZE = 512


class SourceKind(Enum):
    IMAGE = "image"
    PHYSICAL_DISK = "disk"
    PARTITION = "partition"
    LOGICAL_VOLUME = "volume"
    UNKNOWN_DEVICE = "device"


class AccessState(Enum):
    """Last known access to a source; only an actual open decides."""

    UNKNOWN = "unknown"
    AVAILABLE = "available"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"
    UNSUPPORTED = "unsupported"


class MountState(Enum):
    MOUNTED = "mounted"
    UNMOUNTED = "unmounted"
    UNKNOWN = "unknown"


class HealthState(Enum):
    VALID = "valid"
    SOURCE_CHANGED = "source changed"
    SOURCE_REMOVED = "source removed"
    PROOF_LOST = "proof lost"


@dataclass(frozen=True, slots=True)
class SourceDescriptor:
    """A source designated by discovery or by the user. Holds no handle.

    `source_id` is opaque and unique within a discovery `generation`; it is
    never derived from the label. `locator` is the exact native designation
    (path, device node, volume GUID...) and is only interpreted by the backend
    that produced it. A `technical` source (loop device, RAM disk...) is left
    out of the default list but stays selectable on demand.
    """

    source_id: str
    generation: int
    kind: SourceKind
    backend: str
    locator: str
    label: str
    size_hint: int | None = None
    filesystem: str | None = None
    mount_state: MountState = MountState.UNKNOWN
    mount_points: tuple[str, ...] = ()
    access: AccessState = AccessState.UNKNOWN
    parents: tuple[str, ...] = ()
    technical: bool = False


@dataclass(frozen=True, slots=True)
class DiscoveryReport:
    """Result of one discovery pass. Errors are per source or per mechanism;
    an empty `sources` with errors is not the same as "nothing found"."""

    generation: int
    sources: tuple[SourceDescriptor, ...]
    errors: tuple[StorageError, ...] = ()
    complete: bool = True


@dataclass(frozen=True, slots=True)
class Observation:
    """Native evidence about an opened handle, compared to the session baseline.

    `identity` must never change (same object); `version` changes (size,
    modification or change times, media counters) mean the content may have
    changed. Values are native and only compared within one session.
    """

    identity: tuple[int, ...]
    version: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class OpenedInfo:
    """Facts established from the opened handle itself, frozen at open."""

    session_id: int
    source_id: str
    kind: SourceKind
    view: View
    display_block_size: int
    baseline: Observation
    logical_sector_size: int | None = None
    physical_sector_size: int | None = None

    @property
    def size(self) -> int:
        return self.view.size

    @property
    def raw(self) -> bool:
        return self.kind is not SourceKind.IMAGE

    def block_count(self) -> int:
        """Number of display blocks; the last one may be partial."""
        size, block = self.view.size, self.display_block_size
        return (size + block - 1) // block
