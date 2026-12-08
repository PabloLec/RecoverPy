"""Disks larger than 8 GiB that cost a few MiB, for the native bench (§22.3, §22.4).

    python large_fixtures.py sparse <new folder>   # Linux, macOS
    python large_fixtures.py vhd <new folder>      # Windows

A 64 MiB disk never exercises the high 32 bits of an offset. These disks
put distinct markers just below and above 2**31, 2**32 and 8 GiB, and at
the very end, so a wrapped or truncated offset reads the wrong marker
instead of zeros. Everything else reads as zeros. The expected content
comes from the list of markers (`expected`), never from the file.

- `sparse`: a raw sparse file of `SPARSE_SIZE` bytes (a multiple of 4096),
  to attach as a loop device or with hdiutil. Generation stops if the
  filesystem allocates more than `ALLOCATION_CAP`: it never writes 8 GiB.
- `vhd`: a dynamic VHD whose virtual disk is `VHD_SIZE` bytes, stored in a
  14 MiB file with only the blocks holding a marker allocated.

The folder must not exist; the manifest (JSON on stdout) gives the size
and the markers.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

GIB = 1 << 30
SPARSE_SIZE = 8 * GIB + 2 * 4096
GROWTH_STEP = 64 << 20
ALLOCATION_CAP = 16 << 20

VHD_SECTOR = 512
VHD_BLOCK = 2 << 20
VHD_CYLINDER = 16 * 63 * VHD_SECTOR  # 16 heads, 63 sectors per track
VHD_SIZE = (8 * GIB + VHD_CYLINDER - 1) // VHD_CYLINDER * VHD_CYLINDER + VHD_CYLINDER
VHD_HEADER_OFFSET = 512
VHD_TABLE_OFFSET = 1536
UNALLOCATED = 0xFFFFFFFF

TEXT_MARKER = b"RECOVERPY-HIGH-OFFSET-MARKER"
TEXT_MARKER_OFFSET = 4 * GIB + 4096 * 3 + 21  # above 2**32, not sector-aligned


@dataclass(frozen=True)
class Marker:
    offset: int
    data: bytes


def markers(size: int) -> tuple[Marker, ...]:
    """Binary markers around the signed and unsigned 32-bit limits and the
    end, plus one text marker to search for. NUL, Ctrl-Z, CR LF and 0xFF
    show any text translation."""
    positions = (0, 4093, 2**31 - 13, 2**31 + 29, 2**32 - 13, 2**32 + 29, 8 * GIB - 13, size - 41)
    binary = tuple(
        Marker(position, bytes((index + 1, 0, 0x1A, 0x0D, 0x0A, 0xFF))
               + hashlib.sha256(f"marker-{index}".encode()).digest())
        for index, position in enumerate(positions)
    )
    return (*binary, Marker(TEXT_MARKER_OFFSET, TEXT_MARKER))


def expected(marks: tuple[Marker, ...], size: int, offset: int, length: int) -> bytes:
    """What [offset, offset + length) of the disk must hold."""
    end = min(size, offset + length)
    out = bytearray(max(0, end - offset))
    for mark in marks:
        lo, hi = max(mark.offset, offset), min(mark.offset + len(mark.data), end)
        if lo < hi:
            out[lo - offset : hi - offset] = mark.data[lo - mark.offset : hi - mark.offset]
    return bytes(out)


class FixtureUnsupported(RuntimeError):
    """The filesystem cannot hold the fixture cheaply (not sparse)."""


# ---------------------------------------------------------------- sparse raw
def create_sparse(path: Path) -> None:
    """Grow a new file to SPARSE_SIZE in 64 MiB steps by writing one byte at
    each step end, checking it stays sparse, then write the markers."""
    with path.open("xb") as image:

        def write_at(offset: int, data: bytes) -> None:
            image.seek(offset)
            image.write(data)
            image.flush()

        for end in (*range(GROWTH_STEP, SPARSE_SIZE, GROWTH_STEP), SPARSE_SIZE):
            write_at(end - 1, b"\0")
            if allocated(image.fileno()) > ALLOCATION_CAP:
                raise FixtureUnsupported("the filesystem does not keep the file sparse")
        for mark in markers(SPARSE_SIZE):
            write_at(mark.offset, mark.data)
        os.fsync(image.fileno())
    if path.stat().st_size != SPARSE_SIZE:
        raise FixtureUnsupported("unexpected size")


def allocated(fd: int) -> int:
    if sys.platform == "win32":
        raise FixtureUnsupported("use the VHD fixture on Windows")
    return os.fstat(fd).st_blocks * 512


# --------------------------------------------------------------- dynamic VHD
def vhd_checksum(structure: bytearray, at: int) -> None:
    struct.pack_into(">I", structure, at, ~sum(structure) & 0xFFFFFFFF)


def vhd_footer() -> bytes:
    footer = bytearray(512)
    struct.pack_into(">8sIIQI4sI4sQQHBBII16sB", footer, 0,
                     b"conectix", 2, 0x10000, VHD_HEADER_OFFSET, 0,
                     b"RCPY", 0x10000, b"Wi2k", VHD_SIZE, VHD_SIZE,
                     VHD_SIZE // VHD_CYLINDER, 16, 63, 3, 0,  # 3: dynamic disk
                     uuid.UUID("6cdb1a06-826e-4ab1-8c63-47cf5db3975e").bytes, 0)
    vhd_checksum(footer, 64)
    return bytes(footer)


def vhd_header(blocks: int) -> bytes:
    header = bytearray(1024)
    struct.pack_into(">8sQQIIII", header, 0,
                     b"cxsparse", 0xFFFFFFFFFFFFFFFF, VHD_TABLE_OFFSET, 0x10000,
                     blocks, VHD_BLOCK, 0)
    vhd_checksum(header, 36)
    return bytes(header)


def create_vhd(path: Path) -> None:
    """Footer, dynamic header, block table, then only the blocks touched by
    a marker (each: an all-present sector bitmap and its full content),
    then the footer again."""
    blocks = (VHD_SIZE + VHD_BLOCK - 1) // VHD_BLOCK
    table_size = (blocks * 4 + 511) // 512 * 512
    marks = markers(VHD_SIZE)
    used = sorted({offset // VHD_BLOCK for mark in marks
                   for offset in (mark.offset, mark.offset + len(mark.data) - 1)})
    table = bytearray(b"\xff" * table_size)
    with path.open("xb") as vhd:
        vhd.write(vhd_footer())
        vhd.write(vhd_header(blocks))
        vhd.write(table)
        for index in used:
            struct.pack_into(">I", table, index * 4, vhd.tell() // 512)
            vhd.write(b"\xff" * 512)  # every sector of the block is present
            content = expected(marks, VHD_SIZE, index * VHD_BLOCK, VHD_BLOCK)
            vhd.write(content.ljust(VHD_BLOCK, b"\0"))  # a block is always whole
        vhd.write(vhd_footer())
        vhd.seek(VHD_TABLE_OFFSET)
        vhd.write(table)
        vhd.flush()
        os.fsync(vhd.fileno())
    assert path.stat().st_size == VHD_TABLE_OFFSET + table_size + len(used) * (512 + VHD_BLOCK) + 512


def read_vhd(path: Path, offset: int, length: int) -> bytes:
    """Read back the virtual disk of a VHD made by `create_vhd`, to check
    the generator itself (not a VHD parser for anything else)."""
    with path.open("rb") as vhd:
        vhd.seek(VHD_TABLE_OFFSET)
        blocks = (VHD_SIZE + VHD_BLOCK - 1) // VHD_BLOCK
        raw = vhd.read(blocks * 4)
        table = [int.from_bytes(raw[i : i + 4], "big") for i in range(0, len(raw), 4)]
        out = bytearray()
        end = min(VHD_SIZE, offset + length)
        while offset < end:
            index, within = divmod(offset, VHD_BLOCK)
            count = min(end - offset, VHD_BLOCK - within)
            if table[index] == UNALLOCATED:
                out += bytes(count)
            else:
                vhd.seek(table[index] * 512 + 512 + within)
                out += vhd.read(count)
            offset += count
        return bytes(out)


def verify_vhd(path: Path) -> None:
    marks = markers(VHD_SIZE)
    for mark in marks:
        start = max(0, mark.offset - 100)
        assert read_vhd(path, start, 300) == expected(marks, VHD_SIZE, start, 300)
    with path.open("rb") as vhd:
        first = vhd.read(512)
        vhd.seek(-512, os.SEEK_END)
        assert vhd.read(512) == first == vhd_footer()


# ------------------------------------------------------------------ manifest
def generate(kind: str, folder: Path) -> dict[str, object]:
    folder.mkdir()
    if kind == "sparse":
        path, size = folder / "large.img", SPARSE_SIZE
        create_sparse(path)
    elif kind == "vhd":
        path, size = folder / "large.vhd", VHD_SIZE
        create_vhd(path)
        verify_vhd(path)
    else:
        raise ValueError(kind)
    return {
        "path": str(path),
        "size": size,
        "markers": [[mark.offset, mark.data.hex()] for mark in markers(size)],
        "text_marker": [TEXT_MARKER_OFFSET, TEXT_MARKER.decode()],
    }


if __name__ == "__main__":
    print(json.dumps(generate(sys.argv[1], Path(sys.argv[2])), indent=2))
