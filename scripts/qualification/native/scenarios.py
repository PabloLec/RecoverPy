"""What RecoverPy must do with a real attached device (gates G2–G5).

Each scenario drives the production application through `AppDriver` and
states its expectations step by step. The device scenarios only ever touch
the sources designating the attested fixture.
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # driver.py, image_route.py

from driver import AppDriver, expect
from image_route import BLOCK, MarkedImage, check_image_route

from recoverpy.lib.export.models import SaveKind
from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.storage.models import SourceDescriptor, SourceKind

MIB = 1 << 20
READ_CHUNK = 4 * MIB
MARKER = "RECOVERPY-MARKER"
RAW_PARTITION = slice(50 * MIB, 60 * MIB)  # second GPT partition of the fixture

Match = Callable[[SourceDescriptor], bool]


# ------------------------------------------------- recognising the fixture
def device_node(path: str) -> Match:
    return lambda source: source.locator == path


def windows_disk(name: str) -> Match:
    """`PhysicalDriveN`, labelled `PhysicalDriveN (product)`. Windows
    locators are interface paths, which the bench does not know."""
    return lambda source: source.kind is SourceKind.PHYSICAL_DISK and (
        source.label == name or source.label.startswith(f"{name} (")
    )


def windows_partition(disk: str, index: int) -> Match:
    """Partition `index` of `disk`, labelled `PhysicalDriveN partition I [name]`."""
    label = f"{disk} partition {index}"
    return lambda source: source.kind is SourceKind.PARTITION and (
        source.label == label or source.label.startswith(f"{label} ")
    )


def fixture_disk(name: str) -> Match:
    """The whole fixture disk, as the bench names it on this platform."""
    return windows_disk(name) if sys.platform == "win32" else device_node(name)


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
    """The attached fixture and how its sources appear in the list."""

    fixture: Fixture
    disk_name: str  # a device node, or `PhysicalDriveN` on Windows
    raw_partition: Match


# ---------------------------------------------------------------- privileged
def qualify_device(platform: str, attached: AttachedFixture, work: Path) -> dict[str, object]:
    """Read, search and save from the attached fixture as an administrator."""
    expected = attached.fixture.data
    with AppDriver.for_platform(platform) as app:
        disk = app.source(fixture_disk(attached.disk_name), "fixture disk")
        partition = app.source(attached.raw_partition, "fixture raw partition")
        expect(partition.kind is SourceKind.PARTITION, f"partition listed as {partition.kind}")
        return {
            "disk": check_whole_view(app, disk, expected),
            "partition": check_whole_view(app, partition, expected[RAW_PARTITION]),
            "search_and_save": check_search_and_save(app, disk, attached.fixture, work),
        }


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
    the save must never be proven safe: it is refused (SHARED) or asks for a
    consent (UNKNOWN). Nothing is created before the consent; with it, the
    exact bytes are written.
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
        destination = "shared, refused"
    else:
        saved = app.save(folder, consent=first.confirmation)
        expect(saved.kind is SaveKind.SAVED, f"consented save: {saved.kind}")
        expect(Path(str(saved.path)).read_bytes() == block, "saved bytes")
        destination = "unknown, saved after consent"
    app.close()
    return {"hits": len(hits), "destination": destination}


# -------------------------------------------------------------- unprivileged
def check_refused(platform: str, disk_name: str) -> dict[str, object]:
    """An ordinary user sees the fixture but cannot open it."""
    with AppDriver.for_platform(platform) as app:
        disk = app.source(fixture_disk(disk_name), "fixture disk")
        error = app.open_refusal(disk)
        expect(error.kind is ErrorKind.ACCESS_DENIED, f"expected a denial: {error}")
        return {"listed_access": disk.access.value, "open": error.kind.value}


def check_user_image(platform: str, work: Path) -> dict[str, object]:
    """An ordinary user searches an image file and saves a block from it."""
    image = MarkedImage.create(
        work / "user.img", blocks=64, markers={BLOCK * 9 + 5: MARKER.encode()}
    )
    folder = work / "saved"
    folder.mkdir()
    check_image_route(platform, image, MARKER, folder)
    return {"image_route": "PASS"}
