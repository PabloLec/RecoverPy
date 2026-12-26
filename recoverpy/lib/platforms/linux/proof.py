"""Linux source/destination storage proof (reference §15.2–3, §29.1–6).

The destination is a pinned directory descriptor: its mount comes from
`/proc/self/fdinfo/<fd>` joined to `mountinfo` by mount ID (never a path
prefix). The filesystem node backs onto the verified data devices of that
mount. It is complete when nothing else can hold its data:
- FAT family: single-device filesystems;
- XFS without `logdev=` or `rtdev=` in its options: an external log or
  realtime device cannot be used without them, and the kernel shows them;
- ext3/ext4 whose journal is an inode of the data device: jbd2 lists it as
  `/proc/fs/jbd2/<data device>-<inode>` (an external journal is listed
  under its own device name, and no journal gives no entry);
- Btrfs whose members are all known (`btrfs.py`).
Anything else (ext4 without a proven internal journal, overlay, network,
tmpfs) stays incomplete: a raw source then needs a consent, unless
a shared node is known.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from recoverpy.lib.platforms.linux.btrfs import Ioctl, default_ioctl, read_members
from recoverpy.lib.platforms.linux.mountinfo import MountProofLost, MountRow, ProcMounts
from recoverpy.lib.platforms.linux.sysfs import Sysfs
from recoverpy.lib.storage.topology import (
    Graph,
    Node,
    Proof,
    TopologyError,
    closure,
    digest,
    relation,
    unknown_proof,
)

_SINGLE_DEVICE_FS = frozenset({b"vfat", b"msdos", b"exfat"})
_KNOWN_AUXILIARY_FS = frozenset({b"ext2", b"ext3", b"ext4", b"xfs"})
_JOURNALED_EXT = frozenset({b"ext3", b"ext4"})
_XFS_AUXILIARY_OPTIONS = (b"logdev=", b"rtdev=")
_FAILURES = (OSError, ValueError, RuntimeError)


def _mount_source_device(row: MountRow) -> tuple[int, int] | None:
    """Positive hint only (used to find a *shared* device, never to clear one)."""
    if not row.source.startswith(b"/dev/"):
        return None
    try:
        status = os.stat(os.fsdecode(row.source))
    except OSError:
        return None
    if not stat.S_ISBLK(status.st_mode):
        return None
    return os.major(status.st_rdev), os.minor(status.st_rdev)


def xfs_single_device(row: MountRow) -> bool:
    """XFS shows an external log or realtime device in its options."""
    return row.fstype == b"xfs" and not any(
        option.startswith(_XFS_AUXILIARY_OPTIONS) for option in row.super_options.split(b",")
    )


def internal_journal(proc_root: Path, device_name: str) -> bool:
    """jbd2 names the journal of an ext3/ext4 filesystem `<device>-<inode>`
    when it is an inode of that device, and after the journal device itself
    when it is external."""
    prefix = device_name + "-"
    try:
        with os.scandir(proc_root / "fs" / "jbd2") as entries:
            for entry in entries:
                inode = entry.name[len(prefix) :] if entry.name.startswith(prefix) else ""
                if inode.isascii() and inode.isdigit():
                    return True
    except OSError:
        return False
    return False


@dataclass(frozen=True, slots=True)
class Backing:
    """The devices known to hold a mounted filesystem, and why there may be
    others (no reason: these are all of them)."""

    devices: tuple[tuple[int, int], ...]
    reasons: frozenset[str] = frozenset()


def filesystem_node(
    row: MountRow,
    namespace: tuple[int, int],
    keys: dict[tuple[int, int], str],
    backing: Backing,
) -> Node:
    """Node of the mounted filesystem holding the destination directory."""
    reasons = set(backing.reasons)
    parents = [keys[device] for device in backing.devices if device in keys]
    if not parents or len(parents) != len(backing.devices):
        reasons.add("no_verified_data_device")
    hint = _mount_source_device(row)
    if hint is not None and hint not in backing.devices and hint in keys:
        parents.append(keys[hint])
        reasons.add("mount_source_hint")
    key = f"linux-mount:{namespace[0]}:{namespace[1]}:{row.mount_id}"
    return Node(key, tuple(parents), not reasons, False, True, tuple(sorted(reasons)))


class LinuxStorageProof:
    """Implements `storage.contracts.TopologyProbe` for Linux block sources."""

    def __init__(
        self,
        sysfs_root: Path = Path("/sys"),
        proc_root: Path = Path("/proc"),
        *,
        fstat: Callable[[int], os.stat_result] = os.fstat,
        ioctl: Ioctl = default_ioctl,
    ) -> None:
        self._sysfs_root = sysfs_root
        self._proc_root = proc_root
        self._mounts = ProcMounts(proc_root, fstat=fstat)
        self._ioctl = ioctl

    def _backing(self, row: MountRow, directory_fd: int, sysfs: Sysfs) -> Backing:
        if row.fstype == b"btrfs":
            members = read_members(directory_fd, sysfs, self._ioctl)
            return Backing(members.devices, members.reasons)
        devices = (row.dev,) if row.dev[0] != 0 else ()
        if row.fstype in _SINGLE_DEVICE_FS or self._single_device(row, sysfs):
            return Backing(devices)
        if row.fstype in _KNOWN_AUXILIARY_FS:
            return Backing(devices, frozenset({"auxiliary_devices_unverified"}))
        return Backing(devices, frozenset({"filesystem_dependencies_unverified"}))

    def _single_device(self, row: MountRow, sysfs: Sysfs) -> bool:
        if row.fstype == b"xfs":
            return xfs_single_device(row)
        if row.fstype not in _JOURNALED_EXT or row.dev[0] == 0:
            return False
        try:
            path = sysfs.path_of(row.dev)
        except (MountProofLost, *_FAILURES):
            return False
        return internal_journal(self._proc_root, path.name)

    def prove(
        self,
        source: tuple[int, ...],
        directory_fd: int,
        context: tuple[object, ...],
    ) -> Proof:
        """`source` is the block identity frozen at open: (major, minor, seq)."""
        if len(source) != 3:
            return unknown_proof(context, "source_identity_unsupported")
        try:
            mount = self._mounts.observe_directory(directory_fd)
            sysfs = Sysfs(self._sysfs_root)
            backing = self._backing(mount.row, directory_fd, sysfs)
            roots = [(source[0], source[1]), *backing.devices]
            hint = _mount_source_device(mount.row)
            if hint is not None:
                roots.append(hint)
            graph, keys = sysfs.collect(roots)
            if self._backing(mount.row, directory_fd, sysfs) != backing:
                return unknown_proof(context, "filesystem_devices_changed")
        except (MountProofLost, TopologyError, *_FAILURES):
            return unknown_proof(context, "observation_failed")
        source_key = keys.get((source[0], source[1]))
        if source_key is None or not source_key.startswith(
            f"linux-block:{source[0]}:{source[1]}@{source[2] if source[2] >= 0 else None}:"
        ):
            # The device seen now is not the incarnation that was opened.
            return unknown_proof(context, "source_incarnation_changed")
        fs_node = filesystem_node(mount.row, mount.namespace, keys, backing)
        try:
            full = Graph([*graph.nodes.values(), fs_node])
        except TopologyError:
            return unknown_proof(context, "observation_failed")
        a = closure(full, source_key)
        b = closure(full, fs_node.key)
        bound = (*context, mount.directory, mount.row.mount_id)
        return Proof(relation(a, b), digest(bound, a, b), a.reasons | b.reasons)
