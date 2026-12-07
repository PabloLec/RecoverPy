"""Windows raw backend: disks, volumes and unmounted partitions (reference §8, §14.6, §16).

Discovery uses the interface list, the volume enumerator and query-only
handles: no sector is read and nothing is opened for writing. A partition
is listed only when no volume covers it (a volume reads through its own
logical handle, which may differ from the bytes under it: BitLocker).

Opening uses GENERIC_READ with FILE_SHARE_READ | FILE_SHARE_WRITE (required
for mounted volumes, grants no write), OPEN_EXISTING and no flag: no lock,
no dismount, no write. The identity seen on the handle (disk number, or the
volume's disk extents, and the partition range in the table read on that
same handle) must match the discovery; size and sector sizes come from the
handle; 512 is never assumed. Reads seek then read under one lock per
handle into a sector-aligned buffer and accept only the exact count.
"""

from __future__ import annotations

import ctypes as C
from collections.abc import Callable
from dataclasses import dataclass
from itertools import count
from threading import Lock

from recoverpy.lib.platforms.windows import inventory, wire
from recoverpy.lib.platforms.windows.api import (
    FSCTL_ALLOW_EXTENDED_DASD_IO,
    GENERIC_READ,
    IOCTL_DISK_GET_DRIVE_GEOMETRY_EX,
    IOCTL_DISK_GET_DRIVE_LAYOUT_EX,
    IOCTL_DISK_GET_LENGTH_INFO,
    IOCTL_STORAGE_GET_DEVICE_NUMBER,
    IOCTL_STORAGE_QUERY_PROPERTY,
    IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS,
    QUERY_ALIGNMENT,
    SHARE_DEVICE,
    Api,
    ConfigError,
    NativeError,
)
from recoverpy.lib.storage.contracts import OpenedTransport
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError, from_os_error
from recoverpy.lib.storage.geometry import (
    MAX_ALIGNMENT,
    MAX_NATIVE_TRANSFER,
    MAX_OFFSET,
    View,
)
from recoverpy.lib.storage.models import (
    AccessState,
    DiscoveryReport,
    MountState,
    Observation,
    SourceDescriptor,
    SourceKind,
)

BACKEND_NAME = "windows-raw"

# Identity layers: the tuple is (layer, disk, start, end, [disk, start, end]...)
LAYER_DISK = 0
LAYER_VOLUME = 1
LAYER_PARTITION = 2

_FAILURES = (NativeError, ConfigError, wire.Malformed)


def identity_of(layer: int, extents: tuple[wire.Extent, ...]) -> tuple[int, ...]:
    flat: list[int] = [layer]
    for extent in extents:
        flat += [extent.disk, extent.start, extent.end]
    return tuple(flat)


def extents_of(identity: tuple[int, ...]) -> tuple[int, tuple[wire.Extent, ...]] | None:
    """Inverse of `identity_of`; None for anything else."""
    if len(identity) < 4 or (len(identity) - 1) % 3:
        return None
    layer = identity[0]
    if layer not in (LAYER_DISK, LAYER_VOLUME, LAYER_PARTITION):
        return None
    rows = identity[1:]
    extents = tuple(wire.Extent(*rows[i : i + 3]) for i in range(0, len(rows), 3))
    if any(not 0 <= e.start < e.end for e in extents):
        return None
    return layer, extents


def _error(failure: Exception, stage: Stage) -> StorageError:
    if isinstance(failure, OSError):
        return from_os_error(failure, stage)
    return StorageError(ErrorKind.NATIVE_ERROR, stage, detail=type(failure).__name__)


def _geometry_error(detail: str) -> StorageError:
    return StorageError(ErrorKind.INVALID_GEOMETRY, Stage.OPEN, detail=detail)


def _changed(detail: str, stage: Stage = Stage.OPEN) -> StorageError:
    return StorageError(ErrorKind.DEVICE_CHANGED, stage, detail=detail)


@dataclass(frozen=True, slots=True)
class _Expected:
    kind: SourceKind
    locator: str
    extents: tuple[wire.Extent, ...]  # disk: (n, 0, size); partition: its range

    @property
    def layer(self) -> int:
        if self.kind is SourceKind.LOGICAL_VOLUME:
            return LAYER_VOLUME
        return LAYER_PARTITION if self.kind is SourceKind.PARTITION else LAYER_DISK


@dataclass(frozen=True, slots=True)
class Geometry:
    size: int
    logical: int
    physical: int | None


def _sectors(api: Api, opened: int) -> tuple[int, int | None]:
    """Logical/physical sector sizes from the handle (alignment property,
    then the geometry). Never a default."""
    try:
        reply = api.ioctl(opened, IOCTL_STORAGE_QUERY_PROPERTY, QUERY_ALIGNMENT, 28)
        found = wire.alignment(reply, len(reply))
        return found.logical, found.physical
    except _FAILURES:
        pass
    reply = api.ioctl(opened, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, b"", 256)
    _size, sector = wire.geometry_ex(reply, len(reply))
    return sector, None


def read_geometry(api: Api, opened: int) -> Geometry:
    try:
        reply = api.ioctl(opened, IOCTL_DISK_GET_LENGTH_INFO, b"", 8)
        size = wire.length_info(reply, len(reply))
        logical, physical = _sectors(api, opened)
    except _FAILURES as failure:
        raise _error(failure, Stage.OPEN) from None
    if not 512 <= logical <= MAX_ALIGNMENT or logical & (logical - 1):
        raise _geometry_error("logical sector size")
    if size > MAX_OFFSET or size % logical:
        raise _geometry_error("device size")
    return Geometry(size, logical, physical)


def handle_extents(api: Api, opened: int, expected: _Expected) -> tuple[wire.Extent, ...]:
    """What the opened handle itself says it is, in the shape of `expected`."""
    if expected.kind is SourceKind.LOGICAL_VOLUME:
        reply = inventory.query(api, opened, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, initial=32)
        return wire.disk_extents(reply, len(reply))
    reply = api.ioctl(opened, IOCTL_STORAGE_GET_DEVICE_NUMBER, b"", 12)
    number = wire.device_number(reply, len(reply))
    wire.need(number.device_type == inventory.FILE_DEVICE_DISK, "not a disk")
    if expected.kind is SourceKind.PHYSICAL_DISK:
        reply = api.ioctl(opened, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, b"", 256)
        size, _sector = wire.geometry_ex(reply, len(reply))
        return (wire.Extent(number.number, 0, size),)
    reply = inventory.query(api, opened, IOCTL_DISK_GET_DRIVE_LAYOUT_EX)
    want = expected.extents[0]
    length = api.ioctl(opened, IOCTL_DISK_GET_LENGTH_INFO, b"", 8)
    size = wire.length_info(length, len(length))
    logical, _physical = _sectors(api, opened)
    _style, parts = wire.drive_layout(reply, len(reply), size, logical)
    for part in parts:
        if (part.start, part.end) == (want.start, want.end):
            return (wire.Extent(number.number, part.start, part.end),)
    raise wire.Malformed("partition no longer in the table")


class WindowsTransport:
    """Owns one read-only handle; closes it exactly once."""

    def __init__(self, api: Api, opened: int, expected: _Expected, alignment: int) -> None:
        self._api = api
        self._handle = opened
        self._expected = expected
        self._alignment = alignment
        self._lock = Lock()
        self._closed = False

    def read_native(self, offset: int, length: int) -> bytes:
        a = self._alignment
        if (
            type(offset) is not int
            or type(length) is not int
            or not 0 <= offset <= MAX_OFFSET - length
            or not 0 < length <= MAX_NATIVE_TRANSFER
            or offset % a
            or length % a
        ):
            raise StorageError(ErrorKind.INVALID_REQUEST, Stage.READ, offset=offset, length=length)
        owner = C.create_string_buffer(length + a - 1)
        address = (C.addressof(owner) + a - 1) // a * a
        with self._lock:
            if self._closed:
                raise StorageError(ErrorKind.SESSION_CLOSED, Stage.READ)
            try:
                actual = self._api.seek(self._handle, offset)
                if actual != offset:
                    raise StorageError(ErrorKind.NATIVE_ERROR, Stage.READ, detail="seek mismatch")
                got = self._api.read(self._handle, address, length)
            except NativeError as error:
                raise from_os_error(error, Stage.READ, offset=offset, length=length) from None
        if got != length:
            # A raw read inside the announced size is all or nothing (§16.2).
            raise StorageError(ErrorKind.SHORT_READ, Stage.READ, offset=offset, length=length)
        return C.string_at(address, length)

    def observe(self) -> Observation:
        with self._lock:
            if self._closed:
                raise StorageError(ErrorKind.SESSION_CLOSED, Stage.IDENTITY)
            try:
                found = handle_extents(self._api, self._handle, self._expected)
            except _FAILURES as failure:
                raise _error(failure, Stage.IDENTITY) from None
            try:
                geometry = read_geometry(self._api, self._handle)
            except StorageError as error:
                raise StorageError(error.kind, Stage.IDENTITY, detail=error.detail) from None
        if not _same(found, self._expected):
            raise _changed("handle identity", Stage.IDENTITY)
        return Observation(identity_of(self._expected.layer, found), (geometry.size, geometry.logical))

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._api.close(self._handle)
        except NativeError as error:
            raise from_os_error(error, Stage.CLOSE) from None


def _same(found: tuple[wire.Extent, ...], expected: _Expected) -> bool:
    if expected.kind is SourceKind.PHYSICAL_DISK:
        # The disk size is a version (media change), not the identity.
        return len(found) == 1 and found[0].disk == expected.extents[0].disk
    return found == expected.extents


class WindowsRawBackend:
    name = BACKEND_NAME

    def __init__(self, api: Callable[[], Api]) -> None:
        self._api_factory = api
        self._api: Api | None = None
        self._known: dict[str, _Expected] = {}
        self._ordinals = count(1)
        self._lock = Lock()

    def _native(self) -> Api:
        with self._lock:
            if self._api is None:
                self._api = self._api_factory()
            return self._api

    # -------------------------------------------------------------- discovery
    def discover(self, generation: int) -> DiscoveryReport:
        try:
            api = self._native()
        except (OSError, RuntimeError):
            error = StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.DISCOVER, detail="win32")
            return DiscoveryReport(generation, (), (error,), False)
        errors: list[StorageError] = []
        disks: list[inventory.Disk] = []
        try:
            interfaces = inventory.disk_interfaces(api)
        except _FAILURES as failure:
            interfaces = ()
            errors.append(_error(failure, Stage.DISCOVER))
        for interface in interfaces:
            try:
                disks.append(inventory.describe_disk(api, interface))
            except _FAILURES as failure:
                errors.append(_error(failure, Stage.DISCOVER))
        rows = inventory.volume_names(api)
        if not rows.complete:
            errors.append(StorageError(ErrorKind.NATIVE_ERROR, Stage.DISCOVER, detail="volumes"))
        known: dict[str, _Expected] = {}
        sources: list[SourceDescriptor] = []
        covered: set[tuple[int, int]] = set()
        mounted_disks: set[int] = set()
        volumes: list[tuple[SourceDescriptor, _Expected]] = []
        for name in rows.names:
            volume = self._volume(api, name, generation)
            if volume is None:
                continue
            descriptor, expected = volume
            covered.update((e.disk, e.start) for e in expected.extents)
            if descriptor.mount_state is MountState.MOUNTED:
                mounted_disks.update(e.disk for e in expected.extents)
            volumes.append(volume)
        for disk in sorted(disks, key=lambda d: d.number):
            descriptor, expected = self._disk(disk, generation, mounted_disks, rows.complete)
            sources.append(descriptor)
            known[descriptor.source_id] = expected
            for part in self._free_partitions(api, disk, covered, generation):
                descriptor, expected = part
                sources.append(descriptor)
                known[descriptor.source_id] = expected
        for descriptor, expected in volumes:
            sources.append(descriptor)
            known[descriptor.source_id] = expected
        with self._lock:
            self._known = known
        return DiscoveryReport(generation, tuple(sources), tuple(errors), not errors)

    def _new_id(self, generation: int) -> str:
        return f"{BACKEND_NAME}-{generation}-{next(self._ordinals)}"

    def _disk(
        self, disk: inventory.Disk, generation: int, mounted: set[int], complete: bool
    ) -> tuple[SourceDescriptor, _Expected]:
        product = disk.device.product if disk.device is not None else None
        label = f"PhysicalDrive{disk.number}" + (f" ({product})" if product else "")
        state = (
            MountState.MOUNTED
            if disk.number in mounted
            else MountState.UNMOUNTED
            if complete
            else MountState.UNKNOWN
        )
        descriptor = SourceDescriptor(
            source_id=self._new_id(generation),
            generation=generation,
            kind=SourceKind.PHYSICAL_DISK,
            backend=BACKEND_NAME,
            locator=disk.interface,
            label=label,
            size_hint=disk.size,
            mount_state=state,
            access=AccessState.UNKNOWN,
        )
        extent = wire.Extent(disk.number, 0, disk.size)
        return descriptor, _Expected(SourceKind.PHYSICAL_DISK, disk.interface, (extent,))

    def _free_partitions(
        self, api: Api, disk: inventory.Disk, covered: set[tuple[int, int]], generation: int
    ) -> list[tuple[SourceDescriptor, _Expected]]:
        try:
            parts = inventory.partitions(api, disk)
        except _FAILURES:
            return []  # a standard user cannot read the table: not an error
        out: list[tuple[SourceDescriptor, _Expected]] = []
        for part in parts:
            if (disk.number, part.start) in covered:
                continue
            name = f" {part.name}" if part.name else ""
            descriptor = SourceDescriptor(
                source_id=self._new_id(generation),
                generation=generation,
                kind=SourceKind.PARTITION,
                backend=BACKEND_NAME,
                locator=disk.interface,
                label=f"PhysicalDrive{disk.number} partition {part.number}{name}",
                size_hint=part.end - part.start,
                mount_state=MountState.UNMOUNTED,
                access=AccessState.UNKNOWN,
            )
            extent = wire.Extent(disk.number, part.start, part.end)
            out.append((descriptor, _Expected(SourceKind.PARTITION, disk.interface, (extent,))))
        return out

    def _volume(
        self, api: Api, name: str, generation: int
    ) -> tuple[SourceDescriptor, _Expected] | None:
        try:
            extents = inventory.volume_extents(api, name)
        except _FAILURES:
            return None  # no media, CD-ROM, network-backed: not a raw disk volume
        try:
            mounts: tuple[str, ...] | None = inventory.mount_paths(api, name)
        except _FAILURES:
            mounts = None
        filesystem: str | None = None
        volume_label = ""
        try:
            volume_label, fs = api.volume_information(name)
            filesystem = fs or None
        except NativeError:
            pass
        shown = mounts[0] if mounts else name
        label = shown + (f" {volume_label}" if volume_label else "")
        state = (
            MountState.UNKNOWN
            if mounts is None
            else MountState.MOUNTED
            if mounts
            else MountState.UNMOUNTED
        )
        size = extents[0].end - extents[0].start if len(extents) == 1 else None
        descriptor = SourceDescriptor(
            source_id=self._new_id(generation),
            generation=generation,
            kind=SourceKind.LOGICAL_VOLUME,
            backend=BACKEND_NAME,
            locator=name.rstrip("\\"),
            label=label,
            size_hint=size,
            filesystem=filesystem,
            mount_state=state,
            mount_points=mounts or (),
            access=AccessState.UNKNOWN,
        )
        return descriptor, _Expected(SourceKind.LOGICAL_VOLUME, name.rstrip("\\"), extents)

    # ------------------------------------------------------------------- open
    def open(self, descriptor: SourceDescriptor) -> OpenedTransport:
        if descriptor.backend != BACKEND_NAME:
            raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail="backend")
        with self._lock:
            expected = self._known.get(descriptor.source_id)
        if expected is None or expected.locator != descriptor.locator:
            raise _changed("stale descriptor")
        api = self._native()
        try:
            opened = api.open(expected.locator, GENERIC_READ, SHARE_DEVICE)
        except NativeError as error:
            raise from_os_error(error, Stage.OPEN) from None
        transport: WindowsTransport | None = None
        try:
            try:
                found = handle_extents(api, opened, expected)
            except _FAILURES as failure:
                raise _error(failure, Stage.OPEN) from None
            if not _same(found, expected):
                raise _changed("handle identity")
            geometry = read_geometry(api, opened)
            if expected.kind is SourceKind.LOGICAL_VOLUME:
                # Lets the last sectors of the volume be read; grants no write.
                try:
                    api.ioctl(opened, FSCTL_ALLOW_EXTENDED_DASD_IO, b"", 0)
                except NativeError:
                    pass
            if expected.kind is SourceKind.PARTITION:
                part = expected.extents[0]
                view = View(geometry.size, part.start, part.end - part.start, geometry.logical)
            else:
                view = View(geometry.size, 0, geometry.size, geometry.logical)
            transport = WindowsTransport(api, opened, expected, geometry.logical)
            return OpenedTransport(
                transport=transport,
                kind=expected.kind,
                view=view,
                display_block_size=geometry.logical,
                baseline=Observation(
                    identity_of(expected.layer, found), (geometry.size, geometry.logical)
                ),
                logical_sector_size=geometry.logical,
                physical_sector_size=geometry.physical,
            )
        except BaseException:
            if transport is not None:
                transport.close()
            else:
                try:
                    api.close(opened)
                except NativeError:
                    pass
            raise
