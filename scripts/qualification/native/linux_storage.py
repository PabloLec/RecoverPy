"""Real LVM, dm-crypt and Btrfs storage over two loop devices of the bench.

A loop device is never a terminal for the product, so nothing here can be
proven distinct. What is checked is each layer itself: which ones the product
takes as complete, that they really are, and that shared storage is seen.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path

from scenarios import expect

from recoverpy.lib.platforms.linux.btrfs import Members, read_members
from recoverpy.lib.platforms.linux.proof import LinuxStorageProof
from recoverpy.lib.platforms.linux.sysfs import Sysfs
from recoverpy.lib.storage.topology import Relation, closure

Tool = Callable[..., bytes]
PASSPHRASE = b"synthetic fixture"
SNAPSHOT_REASON = "snapshot_storage_unverified"


def _sysfs(device: str) -> Path:
    return Path("/sys/class/block") / Path(os.path.realpath(device)).name


def _number(device: str) -> tuple[int, int]:
    major, minor = (_sysfs(device) / "dev").read_text().split(":")
    return int(major), int(minor)


def _observe(device: str, *loops: str) -> tuple[bool, set[str], set[str]]:
    """Is the mapping `device` complete, why not, and which `loops` back it."""
    numbers = {loop: _number(loop) for loop in loops}
    graph, keys = Sysfs().collect([_number(device), *numbers.values()])
    key = keys[_number(device)]
    members = closure(graph, key).members
    mappings = [graph.nodes[member] for member in members - {keys[n] for n in numbers.values()}]
    reasons = {reason for node in mappings for reason in node.reasons}
    backing = {loop for loop, number in numbers.items() if keys[number] in members}
    return all(node.complete for node in mappings), reasons, backing


def _sectors_written(device: str) -> int:
    return int((_sysfs(device) / "stat").read_text().split()[6])


@contextmanager
def _volume_group(tool: Tool, *loops: str) -> Generator[tuple[str, tuple[str, str]]]:
    """A new volume group on `loops`; LVM is told to look at no other device."""
    only = ("--devices", ",".join(loops))
    name = f"recoverpy{secrets.token_hex(6)}"
    tool("vgcreate", *only, "--physicalextentsize", "1m", name, *loops)
    try:
        yield name, only
    finally:
        tool("vgremove", *only, "--force", "--yes", name)


@contextmanager
def _encrypted(tool: Tool, device: str) -> Generator[str]:
    name = f"recoverpy-crypt-{secrets.token_hex(6)}"
    tool("cryptsetup", "luksFormat", "--batch-mode", "--type", "luks2", "--pbkdf", "pbkdf2",
         "--pbkdf-force-iterations", "1000", "--key-file", "-", device, stdin=PASSPHRASE)
    tool("cryptsetup", "open", "--key-file", "-", device, name, stdin=PASSPHRASE)
    try:
        yield f"/dev/mapper/{name}"
    finally:
        tool("cryptsetup", "close", name)


def check_mapped_volumes(tool: Tool, first: str, second: str) -> dict[str, object]:
    with _volume_group(tool, first, second) as (group, only):
        tool("lvcreate", *only, "--yes", "--name", "data", "--size", "32m", group, first)
        volume = f"/dev/{group}/data"
        expect(_observe(volume, first, second) == (True, set(), {first}), "plain LVM volume")
        with _encrypted(tool, volume) as clear:
            expect(_observe(clear, first, second) == (True, set(), {first}), "LUKS on LVM")

        tool("lvcreate", *only, "--yes", "--snapshot", "--name", "snap", "--size", "8m",
             f"{group}/data", second)
        # The second disk is not listed as backing the volume...
        expect(_observe(volume, first, second) == (False, {SNAPSHOT_REASON}, {first}),
               "LVM volume with a snapshot")
        # ...and yet writing to the volume writes there.
        before = _sectors_written(second)
        with open(volume, "r+b", buffering=0) as handle:
            handle.write(b"\xa5" * 4096)
            os.fsync(handle.fileno())
        copied = _sectors_written(second) - before
        expect(copied > 0, "the snapshot storage received the old data")
    return {"lvm": "complete", "luks_on_lvm": "complete", "snapshot_origin": "incomplete",
            "sectors_copied_to_the_snapshot_disk": copied}


def check_btrfs(tool: Tool, first: str, second: str, mount: Path) -> dict[str, object]:
    """A directory in a subvolume of a filesystem spanning both devices."""
    tool("mkfs.btrfs", "--quiet", "--force", first, second)
    tool("mount", "-t", "btrfs", first, mount)
    try:
        tool("btrfs", "subvolume", "create", mount / "volume")
        out = mount / "volume" / "out"
        out.mkdir()
        fd = os.open(out, os.O_RDONLY)
        try:
            members = Members(tuple(sorted((_number(first), _number(second)))), frozenset())
            expect(read_members(fd, Sysfs()) == members, "Btrfs members")
            for device in (first, second):
                source = (*_number(device), int((_sysfs(device) / "diskseq").read_text()))
                proof = LinuxStorageProof().prove(source, fd, ("bench",))
                expect(proof.relation is Relation.SHARED, f"Btrfs over its source: {proof}")
        finally:
            os.close(fd)
    finally:
        tool("umount", mount)
    return {"members": 2, "each_member_as_source": "refused"}
