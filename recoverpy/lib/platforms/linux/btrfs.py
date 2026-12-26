"""Devices of a mounted Btrfs filesystem (reference §15.3), read-only.

A Btrfs filesystem spans any number of devices and shows none of them in
`st_dev`. The descriptor of a directory gives the filesystem identifier and
its number of devices (`BTRFS_IOC_FS_INFO`, no privilege needed); the kernel
lists the devices under `/sys/fs/btrfs/<identifier>/`:
- `devices/`: a link to each block device present;
- `devinfo/<n>/`: one entry per member, present or not.

The list is complete only when the three counts agree, no member is missing
or being replaced and no exclusive operation (device added, removed or
replaced, balance...) runs. Seed devices are listed but not counted, so such
a filesystem stays incomplete. Every verified device is kept in any case: it
can still reveal storage shared with the source.
"""

from __future__ import annotations

import os
import struct
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from recoverpy.lib.platforms.linux.mountinfo import read_bounded
from recoverpy.lib.platforms.linux.sysfs import Sysfs

# <linux/btrfs.h>: _IOR(0x94, 31, struct btrfs_ioctl_fs_info_args)
BTRFS_IOC_FS_INFO = 0x8400941F
FS_INFO_SIZE = 1024
_FS_INFO = struct.Struct("=QQ16s")  # max_id, num_devices, fsid

MAX_MEMBERS = 256
_ATTR_CAP = 64
_FAILURES = (OSError, ValueError, RuntimeError)

Ioctl = Callable[[int, int, bytearray], int]


def default_ioctl(fd: int, request: int, buffer: bytearray) -> int:
    import fcntl

    return fcntl.ioctl(fd, request, buffer, True)


@dataclass(frozen=True, slots=True)
class Members:
    devices: tuple[tuple[int, int], ...]
    reasons: frozenset[str]  # why other devices may exist


def read_members(fd: int, sysfs: Sysfs, ioctl: Ioctl = default_ioctl) -> Members:
    """The verified devices of the Btrfs filesystem holding directory `fd`."""
    try:
        buffer = bytearray(FS_INFO_SIZE)
        ioctl(fd, BTRFS_IOC_FS_INFO, buffer)
        _, count, identifier = _FS_INFO.unpack_from(buffer)
        folder = sysfs.root / "fs" / "btrfs" / str(uuid.UUID(bytes=identifier))
        links = _names(folder / "devices")
    except _FAILURES:
        return Members((), frozenset({"btrfs_members_unavailable"}))
    reasons: set[str] = set()
    devices: set[tuple[int, int]] = set()
    for name in links:
        try:
            devices.add(sysfs.verify(folder / "devices" / name)[1])
        except _FAILURES:
            reasons.add("btrfs_member_unverified")
    if not _settled(folder, count, len(links)):
        reasons.add("btrfs_members_incomplete")
    return Members(tuple(sorted(devices)), frozenset(reasons))


def _settled(folder: Path, count: int, present: int) -> bool:
    """Are the `present` devices all `count` members, with no change running?"""
    try:
        members = _names(folder / "devinfo")
        return (
            0 < count == present == len(members)
            and _attr(folder / "exclusive_operation") == b"none"
            and all(
                _attr(folder / "devinfo" / member / state) == b"0"
                for member in members
                for state in ("missing", "replace_target")
            )
        )
    except _FAILURES:
        return False


def _names(folder: Path) -> list[str]:
    names = os.listdir(folder)
    if len(names) > MAX_MEMBERS:
        raise ValueError("too many Btrfs members")
    return names


def _attr(path: Path) -> bytes:
    return read_bounded(path, _ATTR_CAP).strip()
