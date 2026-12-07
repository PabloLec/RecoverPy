"""Bounded Windows inventory over the `Api` protocol (reference §8.1, §14.6, §23.4).

Disks come from the GUID_DEVINTERFACE_DISK interface list (never by probing
PhysicalDrive0..N), volumes from FindFirstVolumeW/FindNextVolumeW (closed
with FindVolumeClose), mount points from GetVolumePathNamesForVolumeNameW.
Metadata is read through query-only handles (access 0): enumeration never
reads a sector. Every list is bounded, every retry budgeted, and a failing
stage leaves the others usable (partial report, never an empty success).
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

from recoverpy.lib.platforms.windows import wire
from recoverpy.lib.platforms.windows.api import (
    CR_BUFFER_SMALL,
    ERROR_MORE_DATA,
    ERROR_NO_MORE_FILES,
    GENERIC_READ,
    IOCTL_DISK_GET_DRIVE_GEOMETRY_EX,
    IOCTL_DISK_GET_DRIVE_LAYOUT_EX,
    IOCTL_STORAGE_GET_DEVICE_NUMBER,
    IOCTL_STORAGE_QUERY_PROPERTY,
    IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS,
    QUERY_DEVICE,
    QUERY_ONLY,
    SHARE_DEVICE,
    Api,
    ConfigError,
    NativeError,
)

ATTEMPTS = 8
NAME_CAPACITY = 64  # WCHAR; a volume GUID name is 49 plus its terminator
FILE_DEVICE_DISK = 7

InventoryFailure = (NativeError, ConfigError, wire.Malformed)


@contextmanager
def handle(api: Api, path: str, access: int = QUERY_ONLY) -> Generator[int]:
    """Exactly one close per successful open; a close failure is reported
    unless another failure is already propagating."""
    opened = api.open(path, access, SHARE_DEVICE)
    failed = False
    try:
        yield opened
    except BaseException:
        failed = True
        raise
    finally:
        try:
            api.close(opened)
        except NativeError:
            if not failed:
                raise


def query(api: Api, opened: int, code: int, request: bytes = b"", initial: int = 4096) -> bytes:
    return wire.retry(lambda capacity: api.ioctl(opened, code, request, capacity), initial)


# ------------------------------------------------------------------ listings
def disk_interfaces(api: Api) -> tuple[str, ...]:
    """Present disk interface paths. No partial list on CR_BUFFER_SMALL."""
    for _ in range(ATTEMPTS):
        capacity = api.interface_list_size()
        wire.need(0 < capacity <= 1 << 20, "interface list size")
        try:
            raw = api.interface_list(capacity)
        except ConfigError as error:
            if error.code != CR_BUFFER_SMALL:
                raise
            continue
        names = wire.multi_sz(raw, capacity)
        wire.need(len(set(names)) == len(names), "duplicate interface")
        wire.need(all(name.startswith("\\\\?\\") and len(name) > 4 for name in names), "interface")
        return names
    raise wire.Malformed("interface list retry budget")


@dataclass(frozen=True, slots=True)
class VolumeRows:
    names: tuple[str, ...]
    complete: bool


def volume_names(api: Api) -> VolumeRows:
    names: list[str] = []
    complete = False
    finder: int | None = None
    try:
        try:
            finder, raw = api.find_first_volume(NAME_CAPACITY)
        except NativeError as error:
            if error.winerror == ERROR_NO_MORE_FILES:
                return VolumeRows((), True)
            raise
        names.append(wire.volume_name(wire.one_sz(raw)))
        seen = {names[0].lower()}
        while len(names) < wire.MAX_ROWS:
            try:
                raw = api.find_next_volume(finder, NAME_CAPACITY)
            except NativeError as error:
                if error.winerror != ERROR_NO_MORE_FILES:
                    raise
                complete = True
                break
            name = wire.volume_name(wire.one_sz(raw))
            wire.need(name.lower() not in seen, "duplicate volume")
            seen.add(name.lower())
            names.append(name)
    except InventoryFailure:
        complete = False
    finally:
        if finder is not None:
            try:
                api.find_volume_close(finder)
            except NativeError:
                complete = False
    return VolumeRows(tuple(names), complete)


def mount_paths(api: Api, name: str) -> tuple[str, ...]:
    capacity = 256
    for _ in range(ATTEMPTS):
        try:
            raw, count = api.volume_path_names(name, capacity)
        except NativeError as error:
            if error.winerror != ERROR_MORE_DATA or error.required is None:
                raise
            capacity = max(capacity * 2, error.required)
            wire.need(capacity <= 1 << 20, "mount path budget")
            continue
        wire.need(0 < count <= capacity, "mount path count")
        return wire.multi_sz(raw, count, exact=True)
    raise wire.Malformed("mount path retry budget")


# ------------------------------------------------------------------ metadata
@dataclass(frozen=True, slots=True)
class Disk:
    interface: str
    number: int
    size: int
    sector: int
    device: wire.DeviceDescriptor | None


def describe_disk(api: Api, interface: str) -> Disk:
    """Disk number, size and bus of an interface, through a query-only handle."""
    with handle(api, interface) as opened:
        number = wire.device_number(*_fixed(api, opened, IOCTL_STORAGE_GET_DEVICE_NUMBER, 12))
        wire.need(number.device_type == FILE_DEVICE_DISK, "not a disk")
        size, sector = wire.geometry_ex(*_fixed(api, opened, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, 256))
        try:
            device: wire.DeviceDescriptor | None = device_descriptor(api, opened)
        except InventoryFailure:
            device = None
    return Disk(interface, number.number, size, sector, device)


def device_descriptor(api: Api, opened: int) -> wire.DeviceDescriptor:
    header = api.ioctl(opened, IOCTL_STORAGE_QUERY_PROPERTY, QUERY_DEVICE, 8)
    size = wire.descriptor_size(header, len(header))
    reply = api.ioctl(opened, IOCTL_STORAGE_QUERY_PROPERTY, QUERY_DEVICE, size)
    return wire.descriptor(reply, len(reply))


def volume_extents(api: Api, name: str) -> tuple[wire.Extent, ...]:
    """Disk extents of `\\\\?\\Volume{GUID}\\` (opened without the slash)."""
    with handle(api, name.rstrip("\\")) as opened:
        reply = query(api, opened, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, initial=32)
    return wire.disk_extents(reply, len(reply))


def partitions(api: Api, disk: Disk) -> tuple[wire.Partition, ...]:
    """Partition table, which needs a read-only open (no sector is read)."""
    with handle(api, disk.interface, GENERIC_READ) as opened:
        reply = query(api, opened, IOCTL_DISK_GET_DRIVE_LAYOUT_EX)
    _style, parts = wire.drive_layout(reply, len(reply), disk.size, disk.sector)
    return parts


def _fixed(api: Api, opened: int, code: int, capacity: int) -> tuple[bytes, int]:
    reply = api.ioctl(opened, code, b"", capacity)
    return reply, len(reply)


def physical_drive(number: int) -> str:
    return f"\\\\.\\PhysicalDrive{number}"
