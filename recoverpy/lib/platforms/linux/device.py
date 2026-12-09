"""Linux raw block backend (reference §7, §14.5, §22.2, §30.2).

Discovery reads sysfs and mountinfo only: no device node is opened, no
external command runs. Opening is read-only and verifies, on the opened
handle itself, that it is a block device with the discovered major:minor
(and disk incarnation when the kernel exposes one). Size and sector sizes
come from that handle through ioctls with native-endian buffers; sysfs is
never used to size an opened device, and 512 is never assumed. Access is
decided by the open itself: there is no root check.
"""

from __future__ import annotations

import errno
import os
import stat
import struct
from collections.abc import Callable
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from threading import Lock

from recoverpy.lib.platforms.linux.mountinfo import MountProofLost, MountRow, ProcMounts
from recoverpy.lib.platforms.linux.sysfs import BlockEntry, Sysfs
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

BACKEND_NAME = "linux-block"

# Linux UAPI request codes for the 64-bit ABIs (x86_64, arm64), checked from
# <linux/fs.h>. BLKGETSIZE64 encodes sizeof(size_t): refuse other ABIs.
BLKGETSIZE64 = 0x80081272
BLKSSZGET = 0x1268
BLKPBSZGET = 0x127B
BLKGETDISKSEQ = 0x80081280
ABI_SUPPORTED = struct.calcsize("N") == 8

_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOCTTY", 0)
_NOT_SUPPORTED = frozenset({errno.ENOTTY, errno.EINVAL, getattr(errno, "EOPNOTSUPP", -1)})

Ioctl = Callable[[int, int, bytearray, bool], int]


def _default_ioctl(fd: int, request: int, buffer: bytearray, mutate: bool) -> int:
    import fcntl

    return fcntl.ioctl(fd, request, buffer, mutate)


@dataclass(frozen=True, slots=True)
class BlockGeometry:
    size: int
    logical: int
    physical: int | None
    seq: int | None


def _geometry_error(detail: str) -> StorageError:
    return StorageError(ErrorKind.INVALID_GEOMETRY, Stage.OPEN, detail=detail)


def read_geometry(fd: int, ioctl: Ioctl) -> BlockGeometry:
    """Size and sector sizes of an opened block device, from the handle."""
    if not ABI_SUPPORTED:
        raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail="ioctl ABI")
    try:
        size_buffer = bytearray(8)
        ioctl(fd, BLKGETSIZE64, size_buffer, True)
        logical_buffer = bytearray(4)
        ioctl(fd, BLKSSZGET, logical_buffer, True)
    except OSError as error:
        raise from_os_error(error, Stage.OPEN) from None
    size = struct.unpack("=Q", size_buffer)[0]
    logical = struct.unpack("=i", logical_buffer)[0]
    if not 512 <= logical <= MAX_ALIGNMENT or logical & (logical - 1):
        raise _geometry_error("logical sector size")
    if size == 0:
        # An unbound loop device or an empty card reader: nothing to read,
        # and nothing a stale descriptor could be allowed to open.
        raise StorageError(ErrorKind.NO_MEDIA, Stage.OPEN, detail="empty device")
    if size > MAX_OFFSET or size % logical:
        raise _geometry_error("device size")
    physical: int | None = None
    try:
        physical_buffer = bytearray(4)
        ioctl(fd, BLKPBSZGET, physical_buffer, True)
        physical = struct.unpack("=I", physical_buffer)[0] or None
    except OSError as error:
        if error.errno not in _NOT_SUPPORTED:
            raise from_os_error(error, Stage.OPTIONAL) from None
    return BlockGeometry(size, logical, physical, read_disk_seq(fd, ioctl))


def read_disk_seq(fd: int, ioctl: Ioctl) -> int | None:
    """Disk incarnation (Linux >= 5.15); absent support is not a failure."""
    try:
        buffer = bytearray(8)
        ioctl(fd, BLKGETDISKSEQ, buffer, True)
    except OSError as error:
        if error.errno in _NOT_SUPPORTED:
            return None
        raise from_os_error(error, Stage.OPTIONAL) from None
    return struct.unpack("=Q", buffer)[0] or None


class BlockTransport:
    """Owns one read-only block device fd; closes it exactly once."""

    def __init__(
        self,
        fd: int,
        dev: tuple[int, int],
        *,
        fstat: Callable[[int], os.stat_result],
        ioctl: Ioctl,
    ) -> None:
        self._fd = fd
        self._dev = dev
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
        if not stat.S_ISBLK(status.st_mode) or _rdev(status) != self._dev:
            raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.IDENTITY, detail="device")
        try:
            geometry = read_geometry(self._fd, self._ioctl)
        except StorageError as error:
            raise StorageError(error.kind, Stage.IDENTITY, detail=error.detail) from None
        return block_observation(self._dev, geometry)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            os.close(self._fd)
        except OSError as error:
            raise from_os_error(error, Stage.CLOSE) from None


def _rdev(status: os.stat_result) -> tuple[int, int]:
    return os.major(status.st_rdev), os.minor(status.st_rdev)


def block_observation(dev: tuple[int, int], geometry: BlockGeometry) -> Observation:
    # A new medium in the same drive changes the incarnation or the size.
    seq = geometry.seq if geometry.seq is not None else -1
    return Observation(identity=(dev[0], dev[1], seq), version=(geometry.size, geometry.logical))


@dataclass(frozen=True, slots=True)
class _Expected:
    dev: tuple[int, int]
    seq: int | None
    devnode: str
    kind: SourceKind


def _is_technical(entry: BlockEntry) -> bool:
    """RAM disks, compressed swap and loop devices: listed on demand only."""
    return entry.virtual and entry.name.startswith(("ram", "zram", "loop"))


class LinuxBlockBackend:
    name = BACKEND_NAME

    def __init__(
        self,
        *,
        sysfs_root: Path = Path("/sys"),
        proc_root: Path = Path("/proc"),
        dev_root: Path = Path("/dev"),
        open_device: Callable[[str, int], int] = os.open,
        fstat: Callable[[int], os.stat_result] = os.fstat,
        stat_path: Callable[[str], os.stat_result] = os.stat,
        ioctl: Ioctl = _default_ioctl,
    ) -> None:
        self._sysfs_root = sysfs_root
        self._mounts = ProcMounts(proc_root)
        self._dev_root = dev_root
        self._open = open_device
        self._fstat = fstat
        self._stat = stat_path
        self._ioctl = ioctl
        self._known: dict[str, _Expected] = {}
        self._ordinals = count(1)
        self._lock = Lock()

    # -------------------------------------------------------------- discovery
    def discover(self, generation: int) -> DiscoveryReport:
        errors: list[StorageError] = []
        try:
            sysfs = Sysfs(self._sysfs_root)
            entries, failures = sysfs.entries()
        except (OSError, ValueError) as failure:
            error = (
                from_os_error(failure, Stage.DISCOVER)
                if isinstance(failure, OSError)
                else StorageError(ErrorKind.NATIVE_ERROR, Stage.DISCOVER, detail="sysfs")
            )
            return DiscoveryReport(generation, (), (error,), False)
        if failures:
            errors.append(StorageError(ErrorKind.NATIVE_ERROR, Stage.DISCOVER, detail="entries"))
        try:
            mounts: list[MountRow] | None = list(self._mounts.table().values())
        except (OSError, MountProofLost):
            mounts = None
            errors.append(StorageError(ErrorKind.NATIVE_ERROR, Stage.DISCOVER, detail="mounts"))
        known: dict[str, _Expected] = {}
        sources: list[SourceDescriptor] = []
        for entry in entries:
            if entry.size_bytes == 0:
                continue  # an empty node (unattached loop) has no byte to read
            descriptor, expected = self._describe(entry, generation, mounts)
            known[descriptor.source_id] = expected
            sources.append(descriptor)
        with self._lock:
            self._known = known
        return DiscoveryReport(generation, tuple(sources), tuple(errors), not errors)

    def _describe(
        self, entry: BlockEntry, generation: int, mounts: list[MountRow] | None
    ) -> tuple[SourceDescriptor, _Expected]:
        kind = (
            SourceKind.PARTITION
            if entry.partition
            else SourceKind.LOGICAL_VOLUME
            if entry.virtual
            else SourceKind.PHYSICAL_DISK
        )
        devnode = str(self._dev_root / entry.devname)
        mount_state = MountState.UNKNOWN
        points: tuple[str, ...] = ()
        filesystem: str | None = None
        if mounts is not None:
            rows = [row for row in mounts if self._mounted_on(row, entry.dev)]
            mount_state = MountState.MOUNTED if rows else MountState.UNMOUNTED
            points = tuple(os.fsdecode(row.mountpoint) for row in rows)
            if rows:
                filesystem = rows[0].fstype.decode("ascii", "replace")
        access = AccessState.AVAILABLE if os.access(devnode, os.R_OK) else AccessState.DENIED
        source_id = f"{BACKEND_NAME}-{generation}-{next(self._ordinals)}"
        descriptor = SourceDescriptor(
            source_id=source_id,
            generation=generation,
            kind=kind,
            backend=BACKEND_NAME,
            locator=devnode,
            label=entry.label,
            size_hint=entry.size_bytes,
            filesystem=filesystem,
            mount_state=mount_state,
            mount_points=points,
            access=access,
            technical=_is_technical(entry),
        )
        return descriptor, _Expected(entry.dev, entry.seq, devnode, kind)

    def _mounted_on(self, row: MountRow, dev: tuple[int, int]) -> bool:
        if row.dev == dev:
            return True
        # Filesystems with anonymous device numbers (Btrfs) name their device.
        if not row.source.startswith(b"/dev/"):
            return False
        try:
            status = self._stat(os.fsdecode(row.source))
        except OSError:
            return False
        return stat.S_ISBLK(status.st_mode) and _rdev(status) == dev

    # ------------------------------------------------------------------- open
    def open(self, descriptor: SourceDescriptor) -> OpenedTransport:
        if descriptor.backend != BACKEND_NAME:
            raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail="backend")
        with self._lock:
            expected = self._known.get(descriptor.source_id)
        if expected is None or expected.devnode != descriptor.locator:
            # Only sources of the latest discovery can be opened.
            raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.OPEN, detail="stale descriptor")
        try:
            before = self._stat(expected.devnode)
        except OSError as error:
            raise from_os_error(error, Stage.OPEN) from None
        if not stat.S_ISBLK(before.st_mode):
            raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail="not a block device")
        if _rdev(before) != expected.dev:
            raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.OPEN, detail="device number")
        try:
            fd = self._open(expected.devnode, _OPEN_FLAGS)
        except OSError as error:
            raise from_os_error(error, Stage.OPEN) from None
        transport = BlockTransport(fd, expected.dev, fstat=self._fstat, ioctl=self._ioctl)
        try:
            try:
                opened = self._fstat(fd)
            except OSError as error:
                raise from_os_error(error, Stage.OPEN) from None
            if not stat.S_ISBLK(opened.st_mode) or _rdev(opened) != expected.dev:
                raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.OPEN, detail="handle")
            geometry = read_geometry(fd, self._ioctl)
            if expected.seq is not None and geometry.seq is not None and expected.seq != geometry.seq:
                raise StorageError(ErrorKind.DEVICE_CHANGED, Stage.OPEN, detail="incarnation")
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
                baseline=block_observation(expected.dev, geometry),
                logical_sector_size=geometry.logical,
                physical_sector_size=geometry.physical,
            )
        except BaseException:
            transport.close()
            raise
