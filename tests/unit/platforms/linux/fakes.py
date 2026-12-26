"""Synthetic sysfs/procfs trees (ordinary temporary files, never a device)."""

from __future__ import annotations

import os
from pathlib import Path


def block(root: Path, name: str, dev, *, seq=None, part=None, parent=None, size=None,
          devname=None, dm_name=None, dm_uuid=None):
    path = (root / "devices" / name) if parent is None else parent / name
    path.mkdir(parents=True)
    (path / "dev").write_text(f"{dev[0]}:{dev[1]}\n")
    (path / "subsystem").symlink_to(root / "class" / "block")
    (root / "dev" / "block" / f"{dev[0]}:{dev[1]}").symlink_to(path)
    short = path.name
    (root / "class" / "block" / short).symlink_to(path)
    (path / "uevent").write_text(f"MAJOR={dev[0]}\nMINOR={dev[1]}\nDEVNAME={devname or short}\n")
    if size is not None:
        (path / "size").write_text(f"{size // 512}\n")
    if part is None:
        (path / "slaves").mkdir()
    else:
        (path / "partition").write_text(f"{part}\n")
    if seq is not None:
        (path / "diskseq").write_text(f"{seq}\n")
    if dm_name is not None:
        (path / "dm").mkdir()
        (path / "dm" / "name").write_text(f"{dm_name}\n")
        (path / "dm" / "uuid").write_text(f"{dm_uuid or ''}\n")
    return path


def mapping(root: Path, minor: int, uuid: str, *backing: Path) -> Path:
    """A device-mapper device `dm-<minor>` over `backing`."""
    path = block(root, f"virtual/block/dm-{minor}", (253, minor), seq=200 + minor,
                 dm_name=f"map{minor}", dm_uuid=uuid)
    for device in backing:
        (path / "slaves" / device.name).symlink_to(device)
    return path


def sysfs(root: Path):
    """Two physical disks, two partitions, a dm mapping, an attached loop
    device and an unattached (empty) one."""
    (root / "devices").mkdir()
    (root / "class" / "block").mkdir(parents=True)
    (root / "dev" / "block").mkdir(parents=True)
    a = block(root, "pci/x/block/sda", (8, 0), seq=101, size=8 << 20)
    b = block(root, "pci/y/block/sdb", (8, 16), seq=102, size=4 << 20)
    a1 = block(root, "sda1", (8, 1), part=1, parent=a, size=4 << 20)
    a2 = block(root, "sda2", (8, 2), part=2, parent=a, size=4 << 20)
    dm = block(root, "virtual/block/dm-0", (253, 0), seq=103, size=2 << 20, dm_name="vault")
    loop = block(root, "virtual/block/loop0", (7, 0), seq=104, size=1 << 20)
    block(root, "virtual/block/loop1", (7, 1), seq=105, size=0)
    (dm / "slaves" / "sda1").symlink_to(a1)
    (dm / "slaves" / "sdb").symlink_to(b)
    (a / "holders").mkdir()
    (a / "holders" / "dm-0").symlink_to(dm)
    return {"sda": a, "sdb": b, "sda1": a1, "sda2": a2, "dm": dm, "loop": loop}


FSID = "00112233-4455-6677-8899-aabbccddeeff"


def btrfs(root: Path, *members: Path) -> Path:
    """A settled Btrfs filesystem `FSID` on `members`, in sysfs."""
    folder = root / "fs" / "btrfs" / FSID
    (folder / "devices").mkdir(parents=True)
    (folder / "exclusive_operation").write_text("none\n")
    for number, member in enumerate(members, start=1):
        (folder / "devices" / member.name).symlink_to(member)
        info = folder / "devinfo" / str(number)
        info.mkdir(parents=True)
        (info / "missing").write_text("0\n")
        (info / "replace_target").write_text("0\n")
    return folder


def procfs(root: Path, mountinfo: bytes, fdinfo: dict[int, int] | None = None) -> Path:
    """`self/mountinfo`, `self/ns/mnt` and `self/fdinfo/<fd>` (mnt_id)."""
    (root / "self" / "ns").mkdir(parents=True)
    (root / "self" / "ns" / "mnt").write_text("ns\n")
    (root / "self" / "fdinfo").mkdir()
    (root / "self" / "mountinfo").write_bytes(mountinfo)
    for fd, mount_id in (fdinfo or {}).items():
        (root / "self" / "fdinfo" / str(fd)).write_text(f"pos:\t0\nflags:\t0\nmnt_id:\t{mount_id}\n")
    return root


def mount_line(mount_id: int, dev, point: bytes, fstype: bytes, source: bytes = b"none",
               options: bytes = b"rw") -> bytes:
    return b"%d 1 %d:%d / %s rw shared:1 - %s %s %s\n" % (
        mount_id, dev[0], dev[1], point, fstype, source, options,
    )


def dev_of(fd: int):
    status = os.fstat(fd)
    return os.major(status.st_dev), os.minor(status.st_dev)
