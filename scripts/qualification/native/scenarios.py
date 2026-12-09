"""What RecoverPy must do with a real attached device (gates G2–G5).

Each scenario drives the production application through `AppDriver` and
states its expectations step by step. The device scenarios only ever touch
the sources designating the attested fixture.
"""

from __future__ import annotations

import hashlib
import random
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Protocol

sys.path.insert(0, str(Path(__file__).parents[1]))  # driver.py, image_route.py

import large_fixtures
from driver import AppDriver, expect
from filesystems import Markers, first_per_block, occurrences
from image_route import BLOCK, MarkedImage, check_image_route

from recoverpy.lib.export.models import SaveKind
from recoverpy.lib.search.models import ScanState
from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.storage.models import SourceDescriptor, SourceKind

MIB = 1 << 20
READ_CHUNK = 4 * MIB
MARKER = "RECOVERPY-MARKER"
RAW_PARTITION = slice(50 * MIB, 60 * MIB)  # second GPT partition of the fixture

STALE_REFUSALS = frozenset({
    ErrorKind.NOT_FOUND, ErrorKind.DEVICE_CHANGED, ErrorKind.SOURCE_CHANGED,
    ErrorKind.SOURCE_REMOVED, ErrorKind.PROOF_LOST,
})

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


class DiskContent(Protocol):
    """What an attached fixture disk must read as."""

    @property
    def size(self) -> int: ...

    @property
    def query(self) -> str: ...

    @property
    def query_offsets(self) -> list[int]: ...

    def expected(self, offset: int, length: int) -> bytes: ...


@dataclass(frozen=True)
class Fixture:
    """The 64 MiB GPT disk image, small enough to compare byte for byte."""

    path: Path
    markers: dict[str, int]
    query: str = MARKER

    @cached_property
    def data(self) -> bytes:
        return self.path.read_bytes()

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def query_offsets(self) -> list[int]:
        return sorted(offset for name, offset in self.markers.items() if MARKER in name)

    def expected(self, offset: int, length: int) -> bytes:
        return self.data[offset : offset + length]


@dataclass(frozen=True)
class LargeFixture:
    """A disk of more than 8 GiB, known only by its markers (zeros elsewhere)."""

    path: Path
    size: int
    markers: tuple[large_fixtures.Marker, ...]
    query: str = large_fixtures.TEXT_MARKER.decode()

    @property
    def query_offsets(self) -> list[int]:
        return [large_fixtures.TEXT_MARKER_OFFSET]

    def expected(self, offset: int, length: int) -> bytes:
        return large_fixtures.expected(self.markers, self.size, offset, length)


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
            "search_and_save": check_search_and_save(app, disk, attached.fixture, work / "saved"),
        }


def qualify_large_device(
    platform: str, disk_name: str, fixture: LargeFixture, logical_sector: int, work: Path
) -> dict[str, object]:
    """Read beyond 2**32 bytes on a large attached disk, then search and save there."""
    with AppDriver.for_platform(platform) as app:
        disk = app.source(fixture_disk(disk_name), "large fixture disk")
        return {
            "disk": check_sampled_view(app, disk, fixture, logical_sector),
            "search_and_save": check_search_and_save(app, disk, fixture, work / "saved-large"),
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


def check_sampled_view(
    app: AppDriver, descriptor: SourceDescriptor, fixture: LargeFixture, logical_sector: int
) -> dict[str, object]:
    """Unaligned reads across every marker, random samples, the last sector
    and the end of media of a disk too large to read whole."""
    with app.direct_reader(descriptor) as source:
        info = source.info
        expect(info.raw, "not opened as a raw source")
        expect(info.size == fixture.size, f"size {info.size}, expected {fixture.size}")
        expect(info.logical_sector_size == logical_sector, f"logical sector {info.logical_sector_size}")
        reads = [(max(0, mark.offset - 99), len(mark.data) + 199) for mark in fixture.markers]
        draw = random.Random(20261208)
        reads += [(draw.randrange(fixture.size), draw.randrange(1, 65536)) for _ in range(300)]
        reads = [(offset, min(length, fixture.size - offset)) for offset, length in reads]
        for offset, length in reads:
            got = source.read_exact(offset, length)
            expect(got == fixture.expected(offset, length), f"bytes differ in [{offset}, +{length})")
        last = info.size - logical_sector
        expect(source.read_exact(last, logical_sector) == fixture.expected(last, logical_sector),
               "last sector")
        expect_refused_past_end(lambda: source.read_exact(info.size - 3, 100))
        expect(source.check_health().value == "valid", "health after reads")
        return {"kind": info.kind.value, "size": info.size, "logical_sector": logical_sector,
                "reads_compared": len(reads) + 1}


def expect_refused_past_end(read: Callable[[], bytes]) -> None:
    try:
        read()
    except StorageError as error:
        expect(error.kind in (ErrorKind.OUT_OF_RANGE, ErrorKind.SHORT_READ), f"end: {error.kind}")
    else:
        expect(False, "a read past the end was accepted")


def check_search_and_save(
    app: AppDriver, disk: SourceDescriptor, fixture: DiskContent, folder: Path
) -> dict[str, object]:
    """Find every marker, then save a block next to the fixture file.

    The destination folder and the fixture file share the runner disk, so
    the save must never be proven safe: it is refused (SHARED) or asks for a
    consent (UNKNOWN). Nothing is created before the consent; with it, the
    exact bytes are written.
    """
    app.open(disk)
    hits = app.search(fixture.query, timeout=900)
    expect([hit.offset for hit in hits] == fixture.query_offsets, f"hits at {[h.offset for h in hits]}")
    block = app.preview(hits[-1])
    start = hits[-1].block_index * len(block)
    expect(block == fixture.expected(start, len(block)), "preview bytes")
    app.select()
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


def check_filesystem_disk(
    platform: str, disk_name: str, data: bytes, markers: Markers
) -> dict[str, object]:
    """The disk of a filesystem where files were deleted and replaced.

    Every marker is searched: the hits must be exactly the oracle's (first
    occurrence per display block of the bytes read back from the detached
    file). The live file's marker must be present; the deleted and old
    contents are reported as observed, never required.
    """
    with AppDriver.for_platform(platform) as app:
        disk = app.source(fixture_disk(disk_name), "filesystem disk")
        view = check_whole_view(app, disk, data)
        app.open(disk)
        snapshot = app.controller.poll().source
        assert snapshot is not None
        block = snapshot.display_block_size
        observed: dict[str, object] = {}
        for name, needle in markers.named().items():
            hits = [hit.offset for hit in app.search(needle.decode())]
            oracle = occurrences(data, needle)
            expect(hits == first_per_block(oracle, block), f"{name}: hits {hits}, oracle {oracle}")
            observed[name] = {"occurrences": len(oracle), "hits": len(hits)}
        app.close()
    live = observed["live"]
    expect(isinstance(live, dict) and live["hits"] >= 1, "the live file's marker was not found")
    return {"view": view, "markers": observed}


def check_stale_descriptor(app: AppDriver, stale: SourceDescriptor) -> str:
    """A descriptor listed before its disk was detached and another disk was
    attached must never open that other disk (reference §30.7 RAW-CHANGE)."""
    error = app.open_refusal(stale)
    expect(error.kind in STALE_REFUSALS, f"refused for another reason: {error}")
    return error.kind.value


def check_read_error(platform: str, label: str, error_start: int, error_end: int, *,
                     wide: bool) -> dict[str, object]:
    """A device whose middle cannot be read (device-mapper `error` target).

    Reads before and after the bad range succeed, every read touching it
    fails as a read error (never zeros, never a short success), and a search
    ends FAILED with the frontier at or before the bad range: never
    COMPLETED, never past bytes it could not read (reference §24.5).
    """
    with AppDriver.for_platform(platform) as app:
        device = app.source(lambda source: source.label == label, "read-error device")
        with app.direct_reader(device) as source:
            size = source.info.size
            expect(source.read_exact(0, 4096) == bytes(4096), "good range before")
            expect(source.read_exact(error_end, 4096) == bytes(4096), "good range after")
            failures: list[str] = []
            for offset, length in ((error_start, 512), (error_start - 512, 1024),
                                   (error_end - 512, 4096)):
                try:
                    source.read_exact(offset, length)
                except StorageError as error:
                    failures.append(error.kind.value)
                else:
                    expect(False, f"read of [{offset}, +{length}) succeeded")
        app.open(device)
        expect(app.controller.start_search("RECOVERPY"), "search refused")
        app.wait_scan()
        run = app.controller.poll().run
        assert run is not None
        expect(run.state is ScanState.FAILED, f"scan ended {run.state.value}")
        expect(run.frontier <= error_start, f"frontier {run.frontier} past the bad range")
        expect(run.error is not None, "no error reported")
        assert run.error is not None
        if wide:
            skipped = check_skip_bounded(app, error_start, error_end)
        else:
            skipped = check_skip_unreadable(app, size, error_start, error_end)
        app.close()
        return {"size": size, "read_failures": failures, "scan": run.state.value,
                "frontier": run.frontier, "error": run.error.kind.value,
                "skipping": skipped}


def check_skip_bounded(app: AppDriver, error_start: int, error_end: int) -> dict[str, object]:
    """Skipping a wide unreadable range exceeds the isolation bound: the
    search stops with its own reason instead of reading the whole range
    sector by sector. It may have isolated its first sectors, never more
    than the range itself, and never searched past it."""
    expect(app.controller.can_skip_unreadable(), "skipping not offered")
    expect(app.controller.start_search("\0", skip_unreadable=True), "skipping search refused")
    app.wait_scan()
    run = app.controller.poll().run
    assert run is not None
    expect(run.state is ScanState.FAILED, f"bounded skipping scan ended {run.state.value}")
    expect(run.error is not None and run.error.kind is ErrorKind.READ_ERROR_LIMIT,
           f"bounded skipping error {run.error}")
    expect(run.frontier < error_end, f"frontier {run.frontier} past the bad range")
    assert run.error is not None and run.unreadable is not None
    gaps = [(gap.start, gap.end) for gap in run.unreadable.gaps]
    expect(all(error_start <= a < b <= error_end for a, b in gaps), f"unreadable ranges {gaps}")
    return {"scan": run.state.value, "error": run.error.kind.value,
            "read_errors": run.unreadable.read_errors, "frontier": run.frontier,
            "unreadable": gaps}


def check_skip_unreadable(app: AppDriver, size: int, error_start: int,
                          error_end: int) -> dict[str, object]:
    """The same device searched again, skipping unreadable ranges (§24.4):
    the scan covers the whole device, reports exactly the bad range, and
    invents nothing for it. The device reads as zeros elsewhere, so a NUL
    query hits every display block outside the bad range, and none inside."""
    run = app.controller.poll().run
    expect(app.controller.can_skip_unreadable(), "skipping not offered")
    expect(app.controller.start_search("\0", skip_unreadable=True), "skipping search refused")
    app.wait_scan()
    run = app.controller.poll().run
    assert run is not None
    expect(run.state is ScanState.COMPLETED_WITH_GAPS, f"skipping scan ended {run.state.value}")
    expect(run.frontier == size, f"skipping scan frontier {run.frontier}")
    unreadable = run.unreadable
    assert unreadable is not None
    gaps = [(gap.start, gap.end) for gap in unreadable.gaps]
    expect(gaps == [(error_start, error_end)], f"unreadable ranges {gaps}")
    block = app.opened_block_size()
    hits = app.all_hits()
    offsets = [hit.offset for hit in hits]
    expected = [b * block for b in range(size // block)
                if not error_start <= b * block < error_end]
    expect(offsets == expected, "NUL hits differ from the readable blocks")
    return {"scan": run.state.value, "unreadable": gaps,
            "read_errors": unreadable.read_errors, "hits": len(hits)}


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
