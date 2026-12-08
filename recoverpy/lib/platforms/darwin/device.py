"""macOS raw backend over `/dev/rdiskN` (reference §9.1–4, §14.7, §18.2, §21.4).

Discovery lists published IOMedia objects through IOKit and stats their raw
character nodes; it opens nothing. Kinds come from the provider chain, not
from the name: a whole medium is a physical disk only when nothing virtual
(APFS container, disk image, RAID, CoreStorage) and no other medium lies
under it; `diskNsM` is not proof of a partition.

Opening is read-only on the raw node (O_RDONLY | O_NOFOLLOW): the handle
must be the character device seen at discovery (same st_rdev), and the
IOMedia now published under that BSD name must be the same registry entry.
Size and block size come from DKIOC ioctls on the handle (512 is never
assumed) and must agree with the IOMedia size. A refused open (POSIX
permission, privacy consent, Full Disk Access) is reported as is: nothing
is retried through another node or another privilege.
"""

from __future__ import annotations

import errno
import os
import re
import stat
import struct
from collections.abc import Callable
from dataclasses import dataclass
from itertools import count
from threading import Lock

from recoverpy.lib.platforms.darwin import wire
from recoverpy.lib.platforms.darwin.api import Ancestry, Media, Native, NativeError
from recoverpy.lib.platforms.darwin.wire import Malformed, Mount
from recoverpy.lib.storage.contracts import OpenedTransport
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError, from_os_error
from recoverpy.lib.storage.geometry import MAX_ALIGNMENT, MAX_OFFSET, View
from recoverpy.lib.storage.models import (
    AccessState,
    DiscoveryReport,
    MountState,
    Observation,
    SourceDescriptor,
    SourceKind,
)

BACKEND_NAME = "darwin-raw"

# Provider classes that make a medium virtual or shared: never a physical
# endpoint, and never complete for a topology proof (§15.4).
VIRTUAL_MARKERS = ("APFS", "DiskImage", "HDIX", "RAID", "CoreStorage", "Fusion", "Ramdisk")

_OPEN_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_NOCTTY", 0)
)
_NOT_SUPPORTED = frozenset({errno.ENOTTY, errno.EINVAL, getattr(errno, "EOPNOTSUPP", -1)})
_FAILURES = (NativeError, Malformed)

Ioctl = Callable[[int, int, bytearray, bool], int]


def _default_ioctl(fd: int, request: int, buffer: bytearray, mutate: bool) -> int:
    import fcntl

    return fcntl.ioctl(fd, request, buffer, mutate)


def raw_node(bsd: str) -> str:
    return f"/dev/r{bsd}"


def virtual_marks(class_name: str) -> tuple[str, ...]:
    return tuple(mark for mark in VIRTUAL_MARKERS if mark in class_name)


@dataclass(frozen=True, slots=True)
class Layers:
    """What lies under one medium, from one provider walk."""

    media: tuple[int, ...]  # nearest IOMedia providers
    virtual: tuple[str, ...]  # virtual markers crossed (own class included)
    rooted: bool  # no medium under it: every path ends at the registry root
    complete: bool  # every iterator ended valid, nothing missing


def layers(ancestry: Ancestry, registry_id: int) -> Layers:
    """Nearest media providers of `registry_id`, crossing non-media entries."""
    start = ancestry.entries.get(registry_id)
    if start is None:
        return Layers((), (), False, False)
    found: set[int] = set()
    marks: set[str] = set(virtual_marks(start.class_name))
    complete = ancestry.complete and start.complete
    visited: set[int] = set()
    stack = list(start.parents)
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        entry = ancestry.entries.get(current)
        if entry is None:
            complete = False
            continue
        if entry.media:
            found.add(current)
            continue
        marks.update(virtual_marks(entry.class_name))
        complete = complete and entry.complete
        if not entry.parents:
            continue  # registry root
        stack.extend(entry.parents)
    return Layers(tuple(sorted(found)), tuple(sorted(marks)), not found, complete)


def kind_of(media: Media, under: Layers | None) -> SourceKind:
    if under is None or not under.complete:
        return SourceKind.UNKNOWN_DEVICE
    if under.virtual:
        return SourceKind.LOGICAL_VOLUME
    if media.whole and under.rooted:
        return SourceKind.PHYSICAL_DISK
    if not media.whole and under.media:
        return SourceKind.PARTITION
    return SourceKind.UNKNOWN_DEVICE


@dataclass(frozen=True, slots=True)
class Geometry:
    size: int
    logical: int
    physical: int | None


def _geometry_error(detail: str) -> StorageError:
    return StorageError(ErrorKind.INVALID_GEOMETRY, Stage.OPEN, detail=detail)


def read_geometry(fd: int, ioctl: Ioctl) -> Geometry:
    """Block size and count of an opened raw node, from the handle (§9.3)."""
    try:
        block_buffer = bytearray(4)
        ioctl(fd, wire.DKIOCGETBLOCKSIZE, block_buffer, True)
        count_buffer = bytearray(8)
        ioctl(fd, wire.DKIOCGETBLOCKCOUNT, count_buffer, True)
    except OSError as error:
        raise from_os_error(error, Stage.OPEN) from None
    logical = struct.unpack("=I", block_buffer)[0]
    blocks = struct.unpack("=Q", count_buffer)[0]
    if not 512 <= logical <= MAX_ALIGNMENT or logical & (logical - 1):
        raise _geometry_error("block size")
    if blocks == 0 or blocks > MAX_OFFSET // logical:
        raise _geometry_error("block count")
    physical: int | None = None
    try:
        physical_buffer = bytearray(4)
        ioctl(fd, wire.DKIOCGETPHYSICALBLOCKSIZE, physical_buffer, True)
        physical = struct.unpack("=I", physical_buffer)[0] or None
    except OSError as error:
        if error.errno not in _NOT_SUPPORTED:
            raise from_os_error(error, Stage.OPTIONAL) from None
    return Geometry(blocks * logical, logical, physical)


def identity(registry_id: int, rdev: int) -> tuple[int, int]:
    return (registry_id, rdev)


class DarwinTransport:
    """Owns one read-only raw node fd; closes it exactly once."""

    def __init__(
        self,
        fd: int,
        registry_id: int,
        rdev: int,
        *,
        fstat: Callable[[int], os.stat_result],
        ioctl: Ioctl,
    ) -> None:
        self._fd = fd
        self._registry_id = registry_id
        self._rdev = rdev
        self._fstat = fstat
        self._ioctl = ioctl
        self._lock = Lock()
        self._closed = False

    def read_native(self, offset: int, length: int) -> bytes:
        try:
            return os.pread(self._fd, length, offset)
        except OSError as error:
            raise from_os_error(error, Stage.READ, offset=offset, length=length) from None

    def observe(self) -> Observation:
        try:
            status = self._fstat(self._fd)
        except OSError as error:
            raise from_os_error(error, Stage.IDENTITY) from None
        if not stat.S_ISCHR(status.st_mode) or status.st_rdev != self._rdev:
            raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.IDENTITY, detail="device")
        try:
            geometry = read_geometry(self._fd, self._ioctl)
        except StorageError as error:
            raise StorageError(error.kind, Stage.IDENTITY, detail=error.detail) from None
        return observation(self._registry_id, self._rdev, geometry)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            os.close(self._fd)
        except OSError as error:
            raise from_os_error(error, Stage.CLOSE) from None


def observation(registry_id: int, rdev: int, geometry: Geometry) -> Observation:
    # No universal media counter on macOS (§21.4): the registry entry, the
    # node and the geometry are what one handle can re-prove.
    return Observation(identity=identity(registry_id, rdev), version=(geometry.size, geometry.logical))


@dataclass(frozen=True, slots=True)
class _Expected:
    media: Media
    rdev: int
    locator: str
    kind: SourceKind


_UUID = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")


def _label(media: Media) -> str:
    content = media.content
    if content and not _UUID.fullmatch(content):
        return f"{media.bsd} ({content})"
    return media.bsd



class DarwinRawBackend:
    name = BACKEND_NAME

    def __init__(
        self,
        native: Callable[[], Native],
        *,
        open_device: Callable[[str, int], int] = os.open,
        fstat: Callable[[int], os.stat_result] = os.fstat,
        lstat: Callable[[str], os.stat_result] = os.lstat,
        access: Callable[[str, int], bool] = os.access,
        ioctl: Ioctl = _default_ioctl,
    ) -> None:
        self._native = native
        self._open = open_device
        self._fstat = fstat
        self._lstat = lstat
        self._access = access
        self._ioctl = ioctl
        self._known: dict[str, _Expected] = {}
        self._ordinals = count(1)
        self._lock = Lock()

    # -------------------------------------------------------------- discovery
    def discover(self, generation: int) -> DiscoveryReport:
        errors: list[StorageError] = []
        try:
            native = self._native()
            found = native.media()
        except (*_FAILURES, OSError):
            error = StorageError(ErrorKind.NATIVE_ERROR, Stage.DISCOVER, detail="IOMedia")
            return DiscoveryReport(generation, (), (error,), False)
        if not found.complete:
            errors.append(StorageError(ErrorKind.NATIVE_ERROR, Stage.DISCOVER, detail="IOMedia"))
        rows = [media for media in found.rows if media.size != 0]
        try:
            ancestry: Ancestry | None = native.ancestry(tuple(m.registry_id for m in rows))
        except (*_FAILURES, OSError):
            ancestry = None
            errors.append(StorageError(ErrorKind.NATIVE_ERROR, Stage.DISCOVER, detail="providers"))
        try:
            mounts: tuple[Mount, ...] | None = native.mounts()
        except (*_FAILURES, OSError):
            mounts = None
            errors.append(StorageError(ErrorKind.NATIVE_ERROR, Stage.DISCOVER, detail="mounts"))
        known: dict[str, _Expected] = {}
        sources: list[SourceDescriptor] = []
        for media in sorted(rows, key=lambda m: _natural(m.bsd)):
            locator = raw_node(media.bsd)
            try:
                status = self._lstat(locator)
            except OSError:
                continue  # node not published (yet): nothing to open
            if not stat.S_ISCHR(status.st_mode):
                errors.append(StorageError(ErrorKind.NATIVE_ERROR, Stage.DISCOVER, detail="node"))
                continue
            under = layers(ancestry, media.registry_id) if ancestry is not None else None
            kind = kind_of(media, under)
            descriptor = self._describe(media, kind, locator, generation, mounts)
            known[descriptor.source_id] = _Expected(media, status.st_rdev, locator, kind)
            sources.append(descriptor)
        with self._lock:
            self._known = known
        return DiscoveryReport(generation, tuple(sources), tuple(errors), not errors)

    def _describe(
        self,
        media: Media,
        kind: SourceKind,
        locator: str,
        generation: int,
        mounts: tuple[Mount, ...] | None,
    ) -> SourceDescriptor:
        mount_state = MountState.UNKNOWN
        points: tuple[str, ...] = ()
        filesystem: str | None = None
        if mounts is not None:
            rows = [m for m in mounts if wire.bsd_of_mount_source(m.source) == media.bsd]
            mount_state = MountState.MOUNTED if rows else MountState.UNMOUNTED
            points = tuple(os.fsdecode(row.point) for row in rows)
            if rows:
                filesystem = rows[0].fstype.decode("ascii", "replace")
        # A hint only: privacy consent may still refuse a readable node.
        access = AccessState.AVAILABLE if self._access(locator, os.R_OK) else AccessState.DENIED
        return SourceDescriptor(
            source_id=f"{BACKEND_NAME}-{generation}-{next(self._ordinals)}",
            generation=generation,
            kind=kind,
            backend=BACKEND_NAME,
            locator=locator,
            label=_label(media),
            size_hint=media.size,
            filesystem=filesystem,
            mount_state=mount_state,
            mount_points=points,
            access=access,
        )

    # ------------------------------------------------------------------- open
    def open(self, descriptor: SourceDescriptor) -> OpenedTransport:
        if descriptor.backend != BACKEND_NAME:
            raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail="backend")
        with self._lock:
            expected = self._known.get(descriptor.source_id)
        if expected is None or expected.locator != descriptor.locator:
            raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.OPEN, detail="stale descriptor")
        try:
            before = self._lstat(expected.locator)
        except OSError as error:
            raise from_os_error(error, Stage.OPEN) from None
        if not stat.S_ISCHR(before.st_mode):
            raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail="not a raw node")
        if before.st_rdev != expected.rdev:
            raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.OPEN, detail="device number")
        try:
            fd = self._open(expected.locator, _OPEN_FLAGS)
        except OSError as error:
            raise from_os_error(error, Stage.OPEN) from None
        media = expected.media
        transport = DarwinTransport(
            fd, media.registry_id, expected.rdev, fstat=self._fstat, ioctl=self._ioctl
        )
        try:
            try:
                opened = self._fstat(fd)
            except OSError as error:
                raise from_os_error(error, Stage.OPEN) from None
            if not stat.S_ISCHR(opened.st_mode) or opened.st_rdev != expected.rdev:
                raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.OPEN, detail="handle")
            try:
                current = self._native().lookup(media.bsd)
            except (*_FAILURES, OSError):
                raise StorageError(ErrorKind.PROOF_LOST, Stage.OPEN, detail="IOMedia") from None
            if current is None or current.registry_id != media.registry_id:
                raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.OPEN, detail="registry entry")
            geometry = read_geometry(fd, self._ioctl)
            if current.size is not None and current.size != geometry.size:
                raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.OPEN, detail="size")
            return OpenedTransport(
                transport=transport,
                kind=expected.kind,
                view=View(
                    parent_size=geometry.size,
                    base=0,
                    size=geometry.size,
                    alignment=geometry.logical,
                ),
                display_block_size=geometry.logical,
                baseline=observation(media.registry_id, expected.rdev, geometry),
                logical_sector_size=geometry.logical,
                physical_sector_size=geometry.physical,
            )
        except BaseException:
            transport.close()
            raise


def _natural(bsd: str) -> tuple[int, ...]:
    return tuple(int(part) for part in bsd[4:].split("s"))
