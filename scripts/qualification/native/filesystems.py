"""Deleted and replaced files on a real mounted filesystem (reference §27.6).

The bench formats a fresh disk image with the filesystem of the OS (ext4,
NTFS, APFS), mounts it read-write, and uses the ordinary file API only:

- `live.txt` keeps the LIVE marker (positive control: it must be found);
- `deleted.txt` holds the DELETED marker, then is deleted;
- `replaced.txt` holds the OLD marker, then is atomically replaced by a file
  holding the NEW marker.

After a clean unmount the disk is attached read-only again and searched by
RecoverPy. Whether DELETED and OLD are still on the disk is an observation
of the filesystem, never a requirement. What is required: the product finds
exactly what an independent oracle finds in the bytes of the disk, and the
live marker is there. Markers are unique per run, so nothing older matches.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

FS_SIZE = 64 << 20
FILLER = b"recoverpy filesystem witness. " * 273  # 8190 bytes of plain text
FOLDER = "recoverpy-witness"


@dataclass(frozen=True)
class Markers:
    live: bytes
    deleted: bytes
    old: bytes
    new: bytes

    @classmethod
    def unique(cls) -> Markers:
        token = secrets.token_hex(6).upper()
        return cls(*(f"RPY-{name}-{token}".encode() for name in ("LIVE", "DELETED", "OLD", "NEW")))

    def named(self) -> dict[str, bytes]:
        return {"live": self.live, "deleted": self.deleted, "old": self.old, "new": self.new}


def _write(path: Path, marker: bytes) -> None:
    # The marker sits at the 8 KiB logical boundary of the file, inside text.
    with path.open("xb") as handle:
        handle.write(FILLER + b"\n\n" + marker + b"\n" + FILLER)
        handle.flush()
        os.fsync(handle.fileno())


def _sync_folder(folder: Path) -> None:
    if os.name == "nt":
        return  # directories cannot be opened for fsync on Windows
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def seed_and_transition(root: Path, markers: Markers) -> dict[str, bool]:
    """Write, delete and replace through the file API; return the logical proof."""
    folder = root / FOLDER
    folder.mkdir()
    _write(folder / "live.txt", markers.live)
    _write(folder / "deleted.txt", markers.deleted)
    _write(folder / "replaced.txt", markers.old)
    _sync_folder(folder)
    (folder / "deleted.txt").unlink()
    _write(folder / "replaced.new", markers.new)
    os.replace(folder / "replaced.new", folder / "replaced.txt")
    _sync_folder(folder)
    replaced = (folder / "replaced.txt").read_bytes()
    proof = {
        "live_readable": markers.live in (folder / "live.txt").read_bytes(),
        "deleted_gone": not (folder / "deleted.txt").exists(),
        "replaced_new": markers.new in replaced and markers.old not in replaced,
    }
    if not all(proof.values()):
        raise AssertionError(f"logical file operations: {proof}")
    return proof


def occurrences(data: bytes, needle: bytes) -> list[int]:
    """Every offset of `needle` in `data` (independent of the product)."""
    found: list[int] = []
    start = data.find(needle)
    while start != -1:
        found.append(start)
        start = data.find(needle, start + 1)
    return found


def first_per_block(offsets: list[int], block: int) -> list[int]:
    """What the product lists: the first match of each display block."""
    seen: set[int] = set()
    first: list[int] = []
    for offset in sorted(offsets):
        if offset // block not in seen:
            seen.add(offset // block)
            first.append(offset)
    return first
