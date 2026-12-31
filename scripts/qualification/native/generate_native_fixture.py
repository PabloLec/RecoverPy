"""Generate the synthetic disks of the native bench; print their manifest.

    python generate_native_fixture.py <new folder>

The folder must not exist: no path is ever overwritten. It receives:

- `gpt-512.img` and `gpt-4096.img`: 64 MiB disks with 512- or 4096-byte
  logical sectors, a protective MBR, a primary and a backup GPT, and two
  partitions: "fixture-data" [1 MiB, 49 MiB) and "fixture-raw"
  [50 MiB, 60 MiB). Markers sit on the first and the last bytes of the raw
  partition and across a 4 KiB boundary inside it. With 512-byte sectors,
  the data partition also holds a FAT16 filesystem with one live and one
  deleted file, each starting with its own marker.
- `gpt-512.vhd`: the 512-byte disk followed by a fixed VHD footer, so that
  Windows can attach it.

The manifest (JSON on stdout) gives each file's size and SHA-256, and for
the disks the offset of every marker and the sector range of each partition.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
import sys
import uuid
from binascii import crc32
from dataclasses import dataclass
from pathlib import Path

MIB = 1 << 20
DISK_SIZE = 64 * MIB
SECTOR_SIZES = (512, 4096)

BASIC_DATA = uuid.UUID("EBD0A0A2-B9E5-4433-87C0-68B6B72699C7")
RAW_TYPE = uuid.UUID("A33BCD22-1BBE-4532-959E-14309D13CB89")
NAMESPACE = uuid.UUID("b9d1cda8-2535-4e27-9ded-fad14c66e503")

GPT_ENTRY_SIZE = 128
GPT_ENTRY_COUNT = 128
GPT_ENTRIES_BYTES = GPT_ENTRY_SIZE * GPT_ENTRY_COUNT  # 16 KiB
GPT_HEADER_SIZE = 92

RAW_MARKERS = {
    b"RECOVERPY-MARKER-BOUNDARY-7E21": 56 * MIB - 7,
    b"RECOVERPY-MARKER-FIRST-RAW": 50 * MIB,
    b"RECOVERPY-MARKER-LAST-RAW": 60 * MIB - len(b"RECOVERPY-MARKER-LAST-RAW"),
}
LIVE_FILE = b"RECOVERPY-LIVE-FAT16-84D56"
DELETED_FILE = b"RECOVERPY-DELETED-FAT16-A37B6"


def stable_guid(name: str) -> uuid.UUID:
    """The same GUID on every run, so the fixtures are reproducible."""
    return uuid.uuid5(NAMESPACE, name)


@dataclass(frozen=True)
class Partition:
    first_lba: int
    last_lba: int  # inclusive, as in the GPT
    type_guid: uuid.UUID
    name: str


def partitions(sector: int) -> list[Partition]:
    return [
        Partition(MIB // sector, 49 * MIB // sector - 1, BASIC_DATA, "fixture-data"),
        Partition(50 * MIB // sector, 60 * MIB // sector - 1, RAW_TYPE, "fixture-raw"),
    ]


class Disk:
    """A disk image being written: byte offsets, written once each."""

    def __init__(self, path: Path, sector: int) -> None:
        self.sector = sector
        self.sectors = DISK_SIZE // sector
        self._file = path.open("xb")
        self._file.truncate(DISK_SIZE)

    def put(self, offset: int, data: bytes | bytearray) -> None:
        self._file.seek(offset)
        self._file.write(data)

    def put_sector(self, lba: int, data: bytes) -> None:
        self.put(lba * self.sector, data)

    def close(self) -> None:
        self._file.close()


# --------------------------------------------------------------------- GPT
def protective_mbr(disk: Disk) -> bytes:
    """One 0xEE partition covering the whole disk after LBA 0."""
    mbr = bytearray(disk.sector)
    struct.pack_into("<B3sB3sII", mbr, 446,
                     0, b"\x00\x02\x00", 0xEE, b"\xff" * 3, 1, disk.sectors - 1)
    mbr[510:512] = b"\x55\xaa"
    return bytes(mbr)


def partition_entries(parts: list[Partition], sector: int) -> bytes:
    entries = bytearray(GPT_ENTRIES_BYTES)
    for index, part in enumerate(parts):
        struct.pack_into("<16s16sQQQ72s", entries, GPT_ENTRY_SIZE * index,
                         part.type_guid.bytes_le, stable_guid(f"{sector}-{part.name}").bytes_le,
                         part.first_lba, part.last_lba, 0, part.name.encode("utf-16le"))
    return bytes(entries)


def gpt_header(disk: Disk, my_lba: int, other_lba: int, table_lba: int, entries: bytes) -> bytes:
    table_sectors = GPT_ENTRIES_BYTES // disk.sector
    header = bytearray(disk.sector)
    struct.pack_into("<8sIIIIQQQQ16sQIII", header, 0,
                     b"EFI PART", 0x10000, GPT_HEADER_SIZE, 0, 0,
                     my_lba, other_lba,
                     2 + table_sectors, disk.sectors - table_sectors - 2,  # usable LBAs
                     stable_guid(str(disk.sector)).bytes_le,
                     table_lba, GPT_ENTRY_COUNT, GPT_ENTRY_SIZE, crc32(entries))
    struct.pack_into("<I", header, 16, crc32(header[:GPT_HEADER_SIZE]))
    return bytes(header)


def write_gpt(disk: Disk, parts: list[Partition]) -> None:
    """Primary GPT after the MBR, backup GPT at the end of the disk."""
    entries = partition_entries(parts, disk.sector)
    last = disk.sectors - 1
    backup_table = last - GPT_ENTRIES_BYTES // disk.sector
    disk.put_sector(0, protective_mbr(disk))
    disk.put_sector(1, gpt_header(disk, 1, last, 2, entries))
    disk.put_sector(2, entries)
    disk.put_sector(backup_table, entries)
    disk.put_sector(last, gpt_header(disk, last, 1, backup_table, entries))


def verify_gpt(path: Path, sector: int, parts: list[Partition]) -> None:
    """Read both GPT copies back: signatures, CRCs and partition ranges."""
    with path.open("rb") as image:
        for lba in (1, DISK_SIZE // sector - 1):
            image.seek(lba * sector)
            header = bytearray(image.read(sector))
            assert header[:8] == b"EFI PART"
            stored = int.from_bytes(header[16:20], "little")
            header[16:20] = bytes(4)
            assert crc32(header[:GPT_HEADER_SIZE]) == stored
            image.seek(int.from_bytes(header[72:80], "little") * sector)
            entries = image.read(GPT_ENTRIES_BYTES)
            assert crc32(entries) == int.from_bytes(header[88:92], "little")
            for index, part in enumerate(parts):
                found = struct.unpack_from("<QQ", entries, GPT_ENTRY_SIZE * index + 32)
                assert found == (part.first_lba, part.last_lba)


# ------------------------------------------------------------------- FAT16
FAT_SECTORS_PER_CLUSTER = 4
FAT_ROOT_SECTORS = 32  # 512 root entries


def fat_size(total_sectors: int, sector: int) -> int:
    """Smallest FAT (in sectors) with two bytes per cluster of the volume."""
    size = 1
    while True:
        data = total_sectors - 1 - 2 * size - FAT_ROOT_SECTORS
        if size * sector >= (2 + data // FAT_SECTORS_PER_CLUSTER) * 2:
            return size
        size += 1


def directory_entry(name: bytes, cluster: int, length: int) -> bytes:
    entry = bytearray(32)
    entry[:11] = name
    entry[11] = 0x20  # archive
    struct.pack_into("<HHHI", entry, 22, 0, 0x5821, cluster, length)
    return bytes(entry)


def write_fat16(disk: Disk, part: Partition) -> dict[bytes, int]:
    """A FAT16 volume over `part` with a live file in cluster 2 and a deleted
    one in cluster 3; return where each file's content starts."""
    sector = disk.sector
    start = part.first_lba * sector
    total = 48 * MIB // sector
    fat_sectors = fat_size(total, sector)
    clusters = (total - 1 - 2 * fat_sectors - FAT_ROOT_SECTORS) // FAT_SECTORS_PER_CLUSTER
    assert 4085 <= clusters < 65525, "not a FAT16 cluster count"

    boot = bytearray(sector)
    boot[:3] = b"\xeb\x3c\x90"
    boot[3:11] = b"MSDOS5.0"
    struct.pack_into("<HBHBHHBHHHII", boot, 11,
                     sector, FAT_SECTORS_PER_CLUSTER, 1, 2, 512, 0, 0xF8, fat_sectors,
                     63, 255, part.first_lba, total)
    boot[36] = 0x80
    boot[38] = 0x29
    struct.pack_into("<I", boot, 39, 0x52A1F017)
    boot[43:54] = b"RECOVERPY  "
    boot[54:62] = b"FAT16   "
    boot[510:512] = b"\x55\xaa"
    disk.put(start, boot)

    fat = bytearray(fat_sectors * sector)
    struct.pack_into("<HHH", fat, 0, 0xFFF8, 0xFFFF, 0xFFFF)  # cluster 2 used, 3 free
    disk.put(start + sector, fat)
    disk.put(start + (1 + fat_sectors) * sector, fat)

    root = start + (1 + 2 * fat_sectors) * sector
    cluster_2 = root + FAT_ROOT_SECTORS * sector
    cluster_3 = cluster_2 + FAT_SECTORS_PER_CLUSTER * sector
    disk.put(root, directory_entry(b"LIVE    TXT", 2, len(LIVE_FILE))
             + directory_entry(b"\xe5ELETED TXT", 3, len(DELETED_FILE)))
    disk.put(cluster_2, LIVE_FILE)
    disk.put(cluster_3, DELETED_FILE)
    return {LIVE_FILE: cluster_2, DELETED_FILE: cluster_3}


# -------------------------------------------------------------------- disks
def create_disk(path: Path, sector: int) -> tuple[dict[bytes, int], list[Partition]]:
    """Write one disk; return its markers and partitions."""
    parts = partitions(sector)
    markers = dict(RAW_MARKERS)
    disk = Disk(path, sector)
    try:
        write_gpt(disk, parts)
        for marker, offset in RAW_MARKERS.items():
            disk.put(offset, marker)
        if sector == 512:
            markers.update(write_fat16(disk, parts[0]))
    finally:
        disk.close()
    verify_gpt(path, sector, parts)
    return markers, parts


# ---------------------------------------------------------------------- VHD
def vhd_footer(size: int) -> bytes:
    """The footer of a fixed VHD of `size` bytes (VHD specification 1.0)."""
    sectors = size // 512
    assert sectors == 131072, "the CHS below is only computed for 64 MiB"
    sectors_per_track = 17
    tracks = sectors // sectors_per_track
    heads = max(4, (tracks + 1023) // 1024)
    cylinders = tracks // heads
    assert heads <= 16 and cylinders < 65536
    footer = bytearray(512)
    struct.pack_into(">8sIIQI4sI4sQQHBBII16sB", footer, 0,
                     b"conectix", 2, 0x10000, 0xFFFFFFFFFFFFFFFF, 0,
                     b"RCPY", 0x10000, b"Wi2k", size, size,
                     cylinders, heads, sectors_per_track, 2, 0,  # 2: fixed disk
                     stable_guid("vhd").bytes, 0)
    struct.pack_into(">I", footer, 64, ~sum(footer) & 0xFFFFFFFF)
    return bytes(footer)


def verify_vhd_checksum(footer: bytes) -> None:
    copy = bytearray(footer)
    stored = int.from_bytes(copy[64:68], "big")
    copy[64:68] = bytes(4)
    assert ~sum(copy) & 0xFFFFFFFF == stored


def create_vhd(raw: Path, vhd: Path) -> None:
    footer = vhd_footer(raw.stat().st_size)
    verify_vhd_checksum(footer)
    with raw.open("rb") as source, vhd.open("xb") as target:
        shutil.copyfileobj(source, target)
        target.write(footer)


# ----------------------------------------------------------------- manifest
def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def generate(folder: Path) -> dict[str, dict[str, object]]:
    folder.mkdir()
    manifest: dict[str, dict[str, object]] = {}
    for sector in SECTOR_SIZES:
        path = folder / f"gpt-{sector}.img"
        markers, parts = create_disk(path, sector)
        manifest[path.name] = {
            "bytes": DISK_SIZE,
            "block_size": sector,
            "sha256": sha256(path),
            "markers": {marker.decode(): offset for marker, offset in markers.items()},
            "parts": [[part.first_lba, part.last_lba] for part in parts],
        }
    vhd = folder / "gpt-512.vhd"
    create_vhd(folder / "gpt-512.img", vhd)
    manifest[vhd.name] = {"bytes": vhd.stat().st_size, "sha256": sha256(vhd)}
    return manifest


if __name__ == "__main__":
    print(json.dumps(generate(Path(sys.argv[1])), indent=2))
