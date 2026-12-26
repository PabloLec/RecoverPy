"""Bounded parsers for /proc mountinfo and fdinfo (reference §7.1, §14.5, §29.5).

Pure byte parsing plus bounded reads of procfs. The table is split on the
exact ` - ` separator first, then the four octal escapes are decoded in one
pass, so a literal `\\134040` never becomes a space. Mount IDs identify the
mount containing a descriptor, not physical storage.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

MAX_TABLE = 16 << 20
MAX_LINE = 128 << 10
MAX_ROWS = 65536
MAX_FDINFO = 64 << 10
_U64 = (1 << 64) - 1
_ESCAPES = {b"040": 32, b"011": 9, b"012": 10, b"134": 92}


class MountProofLost(ValueError):
    """The procfs evidence is malformed, truncated or inconsistent."""


def _need(condition: bool, reason: str) -> None:
    if not condition:
        raise MountProofLost(reason)


def parse_uint(raw: bytes, maximum: int = _U64, *, positive: bool = False) -> int:
    _need(
        type(raw) is bytes and 0 < len(raw) <= 20 and all(48 <= x <= 57 for x in raw),
        "malformed integer",
    )
    value = int(raw)
    _need((1 if positive else 0) <= value <= maximum, "integer range")
    return value


def parse_device(raw: bytes) -> tuple[int, int]:
    parts = raw.split(b":")
    _need(len(parts) == 2, "malformed device")
    return parse_uint(parts[0], (1 << 32) - 1), parse_uint(parts[1], (1 << 32) - 1)


def unescape(raw: bytes) -> bytes:
    out = bytearray()
    index = 0
    while index < len(raw):
        if raw[index] == 92:
            code = raw[index + 1 : index + 4]
            _need(code in _ESCAPES, "unknown mount escape")
            out.append(_ESCAPES[code])
            index += 4
        else:
            _need(raw[index] != 0, "NUL in mount field")
            out.append(raw[index])
            index += 1
    return bytes(out)


@dataclass(frozen=True, slots=True)
class MountRow:
    mount_id: int
    parent_id: int
    dev: tuple[int, int]
    root: bytes
    mountpoint: bytes
    options: bytes
    optional: tuple[bytes, ...]
    fstype: bytes
    source: bytes
    super_options: bytes


def parse_mountinfo(data: bytes) -> dict[int, MountRow]:
    _need(
        type(data) is bytes and 0 < len(data) <= MAX_TABLE and data.endswith(b"\n"),
        "mount table bounds or truncation",
    )
    rows: dict[int, MountRow] = {}
    for line in data.split(b"\n")[:-1]:
        _need(0 < len(line) <= MAX_LINE and len(rows) < MAX_ROWS, "mount row bounds")
        fields = line.split(b" ")
        _need(all(fields) and len(fields) >= 10, "mount fields")
        try:
            separator = fields.index(b"-", 6)
        except ValueError:
            raise MountProofLost("missing mount separator") from None
        _need(len(fields) == separator + 4, "mount tail fields")
        mount_id = parse_uint(fields[0], positive=True)
        _need(mount_id not in rows, "duplicate mount ID")
        root, point = unescape(fields[3]), unescape(fields[4])
        # The root may be a pseudo-path (nsfs "net:[...]"); the mount point
        # is always absolute.
        _need(bool(root) and point.startswith(b"/"), "mount path")
        rows[mount_id] = MountRow(
            mount_id,
            parse_uint(fields[1], positive=True),
            parse_device(fields[2]),
            root,
            point,
            fields[5],
            tuple(fields[6:separator]),
            fields[separator + 1],
            unescape(fields[separator + 2]),
            fields[separator + 3],
        )
    return rows


def parse_fdinfo(data: bytes) -> int:
    _need(
        type(data) is bytes and 0 < len(data) <= MAX_FDINFO and data.endswith(b"\n"),
        "fdinfo bounds",
    )
    values = [
        line.partition(b":")[2].strip(b" \t")
        for line in data.split(b"\n")
        if line.startswith(b"mnt_id:")
    ]
    _need(len(values) == 1, "fdinfo mount ID absent or duplicated")
    return parse_uint(values[0], positive=True)


def read_bounded(path: Path, cap: int) -> bytes:
    with path.open("rb") as handle:
        data = handle.read(cap + 1)
    _need(len(data) <= cap, "procfs response cap")
    return data


@dataclass(frozen=True, slots=True)
class DirectoryMount:
    """Mount evidence of one pinned directory descriptor."""

    namespace: tuple[int, int]
    directory: tuple[int, int]
    row: MountRow


def _same_filesystem(row: MountRow, st_dev: int) -> bool:
    """Btrfs gives each subvolume its own anonymous number, never the one of
    the mount table: only the mount ID ties the directory to its mount."""
    if row.fstype == b"btrfs":
        return row.dev[0] == 0 == os.major(st_dev)
    return row.dev == (os.major(st_dev), os.minor(st_dev))


class ProcMounts:
    """Reads mount evidence from a procfs root (injectable for tests)."""

    def __init__(
        self, proc: Path = Path("/proc"), *, fstat: Callable[[int], os.stat_result] = os.fstat
    ) -> None:
        self._proc = proc
        self._fstat = fstat

    def table(self) -> dict[int, MountRow]:
        return parse_mountinfo(read_bounded(self._proc / "self" / "mountinfo", MAX_TABLE))

    def _namespace(self) -> tuple[int, int]:
        status = (self._proc / "self" / "ns" / "mnt").stat()
        return status.st_dev, status.st_ino

    def _observe_once(self, fd: int) -> DirectoryMount:
        before = self._fstat(fd)
        namespace = self._namespace()
        mount_id = parse_fdinfo(read_bounded(self._proc / "self" / "fdinfo" / str(fd), MAX_FDINFO))
        row = self.table().get(mount_id)
        if row is None:
            raise MountProofLost("mount absent (possibly detached)")
        _need(_same_filesystem(row, before.st_dev), "mount device mismatch")
        _need(namespace == self._namespace(), "mount namespace changed")
        after = self._fstat(fd)
        _need((before.st_dev, before.st_ino) == (after.st_dev, after.st_ino), "directory changed")
        return DirectoryMount(namespace, (before.st_dev, before.st_ino), row)

    def observe_directory(self, fd: int) -> DirectoryMount:
        """Two observations of the same pinned descriptor must agree."""
        first = self._observe_once(fd)
        second = self._observe_once(fd)
        _need(first == second, "mount evidence changed")
        return second
