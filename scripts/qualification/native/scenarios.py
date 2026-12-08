"""What RecoverPy must do with a real attached device (gates G2–G5).

Each scenario drives the production application through `AppDriver` and
states its expectations step by step. The device scenarios only ever touch
the descriptors designating the attested fixture.
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # driver.py

from driver import AppDriver, expect

from recoverpy.lib.export.models import SaveKind
from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.storage.models import SourceDescriptor, SourceKind

MIB = 1 << 20
READ_CHUNK = 4 * MIB
MARKER = "RECOVERPY-MARKER"
RAW_PARTITION = slice(50 * MIB, 60 * MIB)  # second GPT partition of the fixture

Match = Callable[[SourceDescriptor], bool]


@dataclass(frozen=True)
class Fixture:
    """The synthetic disk image and where its markers were written."""

    path: Path
    markers: dict[str, int]

    @cached_property
    def data(self) -> bytes:
        return self.path.read_bytes()

    @property
    def marker_offsets(self) -> list[int]:
        return sorted(offset for name, offset in self.markers.items() if MARKER in name)


@dataclass(frozen=True)
class AttachedFixture:
    """How the attached fixture appears in the source list."""

    fixture: Fixture
    is_disk: Match
    is_raw_partition: Match


# ---------------------------------------------------------------- privileged
def qualify_device(platform: str, attached: AttachedFixture, work: Path) -> dict[str, object]:
    """Read, search and save from the attached fixture as an administrator."""
    expected = attached.fixture.data
    with AppDriver.for_platform(platform, show_loop_devices=True) as app:
        disk = app.source(attached.is_disk, "fixture disk")
        partition = app.source(attached.is_raw_partition, "fixture raw partition")
        report: dict[str, object] = {
            "disk": check_whole_view(app, disk, expected),
            "partition": check_whole_view(app, partition, expected[RAW_PARTITION]),
        }
        expect(report["partition"]["kind"] == SourceKind.PARTITION.value, "partition kind")  # type: ignore[index]
        report["search_and_save"] = check_search_and_save(app, disk, attached.fixture, work)
    return report


def check_whole_view(app: AppDriver, descriptor: SourceDescriptor, expected: bytes) -> dict[str, object]:
    """Every byte of the view equals the fixture; the end of media is exact."""
    with app.direct_reader(descriptor) as source:
        info = source.info
        expect(info.raw, "not opened as a raw source")
        expect(info.size == len(expected), f"size {info.size}, expected {len(expected)}")
        expect(info.logical_sector_size == 512, f"logical sector {info.logical_sector_size}")
        digest = hashlib.sha256()
        for offset in range(0, info.size, READ_CHUNK):
            chunk = source.read_exact(offset, min(READ_CHUNK, info.size - offset))
            expect(chunk == expected[offset : offset + len(chunk)], f"bytes differ after {offset}")
            digest.update(chunk)
        expect(source.read_exact(1, 1000) == expected[1:1001], "unaligned read")
        expect(source.read_at(info.size - 3, 100) == expected[-3:], "read clipped at the end")
        expect_refused_past_end(lambda: source.read_exact(info.size - 3, 100))
        expect(source.check_health().value == "valid", "health after reads")
        return {
            "kind": info.kind.value,
            "size": info.size,
            "sha256": digest.hexdigest(),
            "physical_sector": info.physical_sector_size,
        }


def expect_refused_past_end(read: Callable[[], bytes]) -> None:
    try:
        read()
    except StorageError as error:
        expect(error.kind in (ErrorKind.OUT_OF_RANGE, ErrorKind.SHORT_READ), f"end: {error.kind}")
    else:
        expect(False, "a read past the end was accepted")


def check_search_and_save(
    app: AppDriver, disk: SourceDescriptor, fixture: Fixture, work: Path
) -> dict[str, object]:
    """Find every marker, then save a block next to the fixture file.

    The destination folder and the fixture file share the runner disk, so
    the save must never be proven safe: it asks for a consent (UNKNOWN) or
    is refused (SHARED). With the consent, the exact bytes are written.
    """
    app.open(disk)
    hits = app.search(MARKER)
    expect([hit.offset for hit in hits] == fixture.marker_offsets, f"hits at {[h.offset for h in hits]}")
    block = app.preview(hits[-1])
    start = hits[-1].block_index * len(block)
    expect(block == fixture.data[start : start + len(block)], "preview bytes")
    app.select()
    folder = work / "saved"
    folder.mkdir()
    first = app.save(folder)
    expect(first.kind is SaveKind.NOT_CREATED, f"destination proven distinct: {first.kind}")
    expect(not any(folder.iterdir()), "a file was created before any consent")
    if first.confirmation is None:
        expect(first.error is not None and first.error.kind is ErrorKind.SHARED_STORAGE, "refusal")
        app.close()
        return {"hits": len(hits), "destination": "shared"}
    saved = app.save(folder, consent=first.confirmation)
    expect(saved.kind is SaveKind.SAVED, f"consented save: {saved.kind}")
    expect(Path(str(saved.path)).read_bytes() == block, "saved bytes")
    app.close()
    return {"hits": len(hits), "destination": "unknown, saved after consent"}


# -------------------------------------------------------------- unprivileged
def check_refused(platform: str, is_disk: Match) -> dict[str, object]:
    """An ordinary user sees the fixture but cannot open it."""
    with AppDriver.for_platform(platform, show_loop_devices=True) as app:
        disk = app.source(is_disk, "fixture disk")
        error = app.open_refusal(disk)
        expect(error.kind is ErrorKind.ACCESS_DENIED, f"expected a denial: {error}")
        return {"listed_access": disk.access.value, "open": error.kind.value}


def check_image_route(platform: str, work: Path) -> dict[str, object]:
    """An ordinary user searches an image file and saves a block from it."""
    data = bytearray(b"." * (512 * 64))
    data[512 * 9 + 5 : 512 * 9 + 5 + len(MARKER)] = MARKER.encode()
    image = work / "user.img"
    image.write_bytes(bytes(data))
    folder = work / "saved"
    folder.mkdir()
    with AppDriver.for_platform(platform) as app:
        app.open_image(image)
        hits = app.search(MARKER)
        expect([hit.offset for hit in hits] == [512 * 9 + 5], "image hit")
        app.preview(hits[0])
        app.select()
        saved = app.save(folder)
        expect(saved.kind is SaveKind.SAVED, f"image save: {saved.kind}")
        expect(Path(str(saved.path)).read_bytes() == bytes(data[512 * 9 : 512 * 10]), "saved bytes")
    expect(image.read_bytes() == bytes(data), "the image was modified")
    return {"image_route": "PASS"}


def windows_disk(number: int) -> Match:
    name = f"PhysicalDrive{number}"
    return lambda s: s.kind is SourceKind.PHYSICAL_DISK and (s.label == name or s.label.startswith(name + " "))


def windows_partition(number: int, index: int) -> Match:
    return lambda s: s.kind is SourceKind.PARTITION and s.label.startswith(f"PhysicalDrive{number} partition {index}")
