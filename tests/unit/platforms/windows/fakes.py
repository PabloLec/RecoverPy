"""A scripted Win32 surface: disks and volumes backed by bytes, no OS call.

It enforces what the real API would: read access for the IOCTLs that need
it, exact handle ownership, seek before read, buffer growth codes. It does
not simulate the Windows kernel; native jobs check the real one.
"""

from __future__ import annotations

import ctypes as C
from dataclasses import dataclass, field
from struct import pack, pack_into
from uuid import UUID

from recoverpy.lib.platforms.windows import api as w
from recoverpy.lib.platforms.windows.api import ConfigError, NativeError

GPT_DATA = UUID("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7")


def wide(text: str) -> bytes:
    return text.encode("utf-16-le")


@dataclass
class FakeDisk:
    number: int
    data: bytearray
    sector: int = 512
    physical: int = 4096
    bus: int = 11  # SATA
    product: str = "FAKE DISK"
    partitions: list[tuple[int, int]] = field(default_factory=list)  # (start, end)
    reported: int | None = None  # number the handle answers, if renumbered
    hosts: list[str] | None = None  # volumes holding its file; None: query refused

    @property
    def interface(self) -> str:
        return f"\\\\?\\disk#fake{self.number}"


@dataclass
class FakeVolume:
    guid: str
    extents: list[tuple[int, int, int]]  # (disk, start, end)
    mounts: list[str] = field(default_factory=list)
    label: str = ""
    filesystem: str = "NTFS"

    @property
    def name(self) -> str:
        return f"\\\\?\\Volume{{{self.guid}}}\\"


def device_number(number: int, partition: int = 0xFFFFFFFF) -> bytes:
    return pack("<3I", 7, number, partition)


def geometry(size: int, sector: int) -> bytes:
    out = bytearray(40)
    pack_into("<I", out, 20, sector)
    pack_into("<q", out, 24, size)
    return bytes(out)


def alignment(logical: int, physical: int) -> bytes:
    return pack("<7I", 28, 28, 64, 0, logical, physical, 0)


def descriptor(bus: int, product: str, removable: bool = False) -> bytes:
    out = bytearray(96)
    pack_into("<II", out, 0, 96, 96)
    out[10] = int(removable)
    pack_into("<IIII", out, 12, 40, 48, 0, 72)  # vendor, product, revision, serial
    pack_into("<I", out, 28, bus)
    out[40:44] = b"ACME"
    encoded = product.encode("ascii")[:20]
    out[48 : 48 + len(encoded)] = encoded
    out[72:80] = b"SERIAL1\0"
    return bytes(out)


def layout(disk: FakeDisk) -> bytes:
    count = len(disk.partitions)
    out = bytearray(48 + 144 * count)
    pack_into("<II", out, 0, 1, count)
    size = len(disk.data)
    pack_into("<qqI", out, 24, disk.sector, size - 2 * disk.sector, 128)
    for index, (start, end) in enumerate(disk.partitions):
        position = 48 + 144 * index
        pack_into("<I4xqqI", out, position, 1, start, end - start, index + 1)
        out[position + 32 : position + 48] = GPT_DATA.bytes_le
        out[position + 48 : position + 64] = UUID(int=disk.number * 100 + index + 1).bytes_le
        name = wide(f"part{index + 1}")
        out[position + 72 : position + 72 + len(name)] = name
    return bytes(out)


def dependency(rows: list[tuple[str | None, str | None]], base: int) -> bytes:
    """STORAGE_DEPENDENCY_INFO version 2 located at address `base`."""
    out = bytearray(pack("<II", 2, len(rows)) + bytes(64 * len(rows)))
    for index, strings in enumerate(rows):
        for column, text in enumerate((*strings, None, "\\secret\\path.vhd")):
            if text is not None:
                pack_into("<Q", out, 8 + 64 * index + 32 + 8 * column, base + len(out))
                out += wide(text + "\0")
    return bytes(out)


def extents(rows: list[tuple[int, int, int]]) -> bytes:
    out = bytearray(8 + 24 * len(rows))
    pack_into("<I", out, 0, len(rows))
    for index, (disk, start, end) in enumerate(rows):
        pack_into("<I4xqq", out, 8 + 24 * index, disk, start, end - start)
    return bytes(out)


_NEEDS_READ = {w.IOCTL_DISK_GET_LENGTH_INFO, w.IOCTL_DISK_GET_DRIVE_LAYOUT_EX}


@dataclass
class _Open:
    target: object
    access: int
    flags: int
    position: int = 0


class FakeApi:
    def __init__(self, disks=(), volumes=(), directories=None) -> None:
        self.disks = {d.number: d for d in disks}
        self.volumes = {v.guid: v for v in volumes}
        self.directories = dict(directories or {})  # path -> volume guid (None: network)
        self.handles: dict[int, _Open] = {}
        self.next_handle = 1 << 40  # above 32 bits on purpose
        self.closed: list[int] = []
        self.read_denied = False
        self.short_reads = False
        self.bad_seek = False
        self.calls: list[str] = []

    # ------------------------------------------------------------ handles
    def _resolve(self, path: str) -> object:
        for disk in self.disks.values():
            if path in (disk.interface, f"\\\\.\\PhysicalDrive{disk.number}"):
                return disk
        for volume in self.volumes.values():
            if path == volume.name.rstrip("\\"):
                return volume
        if path in self.directories:
            return ("directory", path)
        raise NativeError(2, "CreateFileW")

    def open(self, path, access, share, flags=0):
        target = self._resolve(path)
        if access & w.GENERIC_READ and self.read_denied and not isinstance(target, tuple):
            raise NativeError(5, "CreateFileW")
        handle = self.next_handle
        self.next_handle += 8
        self.handles[handle] = _Open(target, access, flags)
        return handle

    def close(self, handle):
        if handle not in self.handles:
            raise NativeError(6, "CloseHandle")
        del self.handles[handle]
        self.closed.append(handle)

    def _get(self, handle) -> _Open:
        if handle not in self.handles:
            raise NativeError(6, "invalid handle")
        return self.handles[handle]

    # ------------------------------------------------------------- ioctls
    def ioctl(self, handle, code, request, capacity):
        assert code in w.CONTROL_CODES
        opened = self._get(handle)
        self.calls.append(hex(code))
        if code in _NEEDS_READ and not opened.access & w.GENERIC_READ:
            raise NativeError(5, "DeviceIoControl")
        target = opened.target
        reply = self._reply(target, code, request)
        if len(reply) > capacity:
            if code == w.IOCTL_STORAGE_QUERY_PROPERTY:
                return reply[:capacity]
            raise NativeError(234 if code != w.IOCTL_STORAGE_GET_DEVICE_NUMBER else 122, "ioctl")
        return reply

    def _reply(self, target, code, request):
        if isinstance(target, FakeDisk):
            size = len(target.data)
            if code == w.IOCTL_STORAGE_GET_DEVICE_NUMBER:
                number = target.number if target.reported is None else target.reported
                return device_number(number)
            if code == w.IOCTL_DISK_GET_DRIVE_GEOMETRY_EX:
                return geometry(size, target.sector)
            if code == w.IOCTL_DISK_GET_LENGTH_INFO:
                return pack("<q", size)
            if code == w.IOCTL_DISK_GET_DRIVE_LAYOUT_EX:
                return layout(target)
            if code == w.IOCTL_STORAGE_QUERY_PROPERTY:
                if request == w.QUERY_ALIGNMENT:
                    return alignment(target.sector, target.physical)
                return descriptor(target.bus, target.product)
        if isinstance(target, FakeVolume):
            if code == w.IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS:
                return extents(target.extents)
            if code == w.IOCTL_DISK_GET_LENGTH_INFO:
                return pack("<q", sum(e - s for _, s, e in target.extents))
            if code == w.IOCTL_STORAGE_QUERY_PROPERTY and request == w.QUERY_ALIGNMENT:
                disk = self.disks[target.extents[0][0]]
                return alignment(disk.sector, disk.physical)
            if code == w.FSCTL_ALLOW_EXTENDED_DASD_IO:
                return b""
        raise NativeError(1, "DeviceIoControl")

    # --------------------------------------------------------------- data
    def _bytes_of(self, target) -> bytearray:
        if isinstance(target, FakeDisk):
            return target.data
        disk, start, end = target.extents[0]
        return self.disks[disk].data[start:end]

    def seek(self, handle, offset):
        opened = self._get(handle)
        opened.position = offset + (512 if self.bad_seek else 0)
        return opened.position

    def read(self, handle, address, length):
        opened = self._get(handle)
        assert opened.access & w.GENERIC_READ
        data = self._bytes_of(opened.target)[opened.position : opened.position + length]
        if self.short_reads:
            data = data[: len(data) // 2]
        C.memmove(address, bytes(data), len(data))
        opened.position += len(data)
        return len(data)

    # ---------------------------------------------------------- inventory
    def interface_list_size(self):
        return sum(len(d.interface) + 1 for d in self.disks.values()) + 1

    def interface_list(self, capacity):
        raw = wide("".join(d.interface + "\0" for d in self.disks.values()) + "\0")
        if len(raw) > 2 * capacity:
            raise ConfigError(w.CR_BUFFER_SMALL, "list")
        return raw + b"\xff" * (2 * capacity - len(raw))

    def find_first_volume(self, capacity):
        names = [v.name for v in self.volumes.values()]
        if not names:
            raise NativeError(18, "FindFirstVolumeW")
        handle = self.open_finder(names)
        return handle, self._name(names[0], capacity)

    def open_finder(self, names):
        handle = self.next_handle
        self.next_handle += 8
        self.handles[handle] = _Open(("finder", list(names[1:])), 0, 0)
        return handle

    def _name(self, name, capacity):
        raw = wide(name + "\0")
        assert len(raw) <= 2 * capacity
        return raw + b"\xff" * (2 * capacity - len(raw))

    def find_next_volume(self, handle, capacity):
        _, rest = self._get(handle).target
        if not rest:
            raise NativeError(18, "FindNextVolumeW")
        return self._name(rest.pop(0), capacity)

    def find_volume_close(self, handle):
        self.close(handle)

    def volume_path_names(self, name, capacity):
        volume = next(v for v in self.volumes.values() if v.name == name)
        raw = wide("".join(m + "\0" for m in volume.mounts) + "\0")
        count = len(raw) // 2
        if count > capacity:
            raise NativeError(234, "paths", required=count)
        return raw + b"\0" * (2 * capacity - len(raw)), count

    def volume_information(self, root):
        volume = next(v for v in self.volumes.values() if v.name.rstrip("\\") == root.rstrip("\\"))
        return volume.label, volume.filesystem

    def final_path(self, handle, capacity, flags):
        assert flags == w.VOLUME_NAME_GUID
        target = self._get(handle).target
        path = target[1] if isinstance(target, tuple) else None
        guid = self.directories.get(path)
        if guid is None:
            raise NativeError(1, "GetFinalPathNameByHandleW")  # network share
        text = f"\\\\?\\Volume{{{guid}}}\\out"
        if len(text) >= capacity:
            return b"", len(text) + 1
        raw = wide(text + "\0")
        return raw + b"\xff" * (2 * capacity - len(raw)), len(text)

    def file_id(self, handle):
        return bytes(24)

    def storage_dependency(self, handle, capacity):
        target = self._get(handle).target
        if not isinstance(target, FakeDisk) or target.hosts is None:
            raise NativeError(5, "GetStorageDependencyInformation")
        base = 1 << 36
        device = f"\\\\.\\PHYSICALDRIVE{target.number}"
        reply = dependency([(device, f"\\\\?\\Volume{{{guid}}}\\") for guid in target.hosts], base)
        if len(reply) > capacity:
            raise NativeError(122, "GetStorageDependencyInformation")
        return reply, base
