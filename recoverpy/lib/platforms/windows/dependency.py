"""Volumes hosting the file behind a virtual disk (reference §19.5).

A mounted VHD, VHDX or ISO is a disk of its own whose bytes live in a file of
another volume. `GetStorageDependencyInformation` names that volume. The
answer is a lead: the caller reads the disks of the volume itself. It can only
reveal shared storage; no answer, or another host, never proves a virtual
disk distinct.

Version 2 reply, 64-bit layout: version (u32), count (u32), then rows of 64
bytes whose strings are absolute addresses. An address is only followed inside
the reply, after the rows. Paths of files are neither read nor reported.
"""

from __future__ import annotations

from struct import unpack_from

from recoverpy.lib.platforms.windows import wire
from recoverpy.lib.platforms.windows.api import (
    STORAGE_DEPENDENCY_ROW,
    STORAGE_DEPENDENCY_VERSION,
    Api,
)

_HEAD = 8
_DEVICE_AT, _HOST_AT = 32, 40  # DependencyDeviceName, HostVolumeName
_MAX_ROWS = 4096
_MAX_EXAMINED = 1 << 20  # UTF-16 units, over all the strings of a reply


def host_volumes(api: Api, opened: int, number: int) -> tuple[str, ...]:
    """GUIDs of the volumes hosting disk `number`, opened as `opened`."""
    base = 0

    def call(capacity: int) -> bytes:
        nonlocal base
        reply, base = api.storage_dependency(opened, capacity)
        return reply

    reply = wire.retry(call)
    device = f"\\\\.\\PhysicalDrive{number}".casefold()
    return tuple(
        sorted(
            {
                _guid(host)
                for name, host in parse(reply, base)
                if name is not None and host is not None and name.casefold() == device
            }
        )
    )


def _guid(host: str) -> str:
    # Documented with a final backslash, which Windows Server 2025 leaves out.
    return wire.volume_guid(wire.volume_name(host if host.endswith("\\") else host + "\\"))


def parse(reply: bytes, base: int) -> tuple[tuple[str | None, str | None], ...]:
    """(device, host volume) of each row of a reply that was at `base`."""
    wire.need(_HEAD <= len(reply) <= wire.CAP and base > 0 and base % 8 == 0, "dependency reply")
    version, count = unpack_from("<II", reply)
    wire.need(version == STORAGE_DEPENDENCY_VERSION, "dependency version")
    wire.need(count <= min(_MAX_ROWS, (len(reply) - _HEAD) // STORAGE_DEPENDENCY_ROW), "dependency count")
    strings = _Strings(reply, base, _HEAD + count * STORAGE_DEPENDENCY_ROW)
    rows = range(_HEAD, strings.start, STORAGE_DEPENDENCY_ROW)
    return tuple((strings.at(row + _DEVICE_AT), strings.at(row + _HOST_AT)) for row in rows)


class _Strings:
    """The strings of a reply, from `start` to its end."""

    def __init__(self, reply: bytes, base: int, start: int) -> None:
        self.start = start
        self._reply = reply
        self._base = base
        self._examined = 0

    def at(self, position: int) -> str | None:
        """The string whose address is stored at `position`; None if null."""
        address = unpack_from("<Q", self._reply, position)[0]
        if address == 0:
            return None
        begin = address - self._base
        wire.need(self.start <= begin < len(self._reply) and begin % 2 == 0, "dependency address")
        end = begin
        while self._reply[end : end + 2] != b"\0\0":
            end += 2
            self._examined += 1
            wire.need(end + 2 <= len(self._reply), "unterminated dependency string")
            wire.need(end - begin < 2 * wire.MAX_WCHARS, "dependency string budget")
            wire.need(self._examined <= _MAX_EXAMINED, "dependency budget")
        return wire.utf16(self._reply[begin:end])
