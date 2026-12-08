"""The product route on an attested, read-only attached fixture (gates G3–G5).

Called by `run_fixture.py` only after the attachment was attested to be the
fixture file it created. Every step goes through RecoverPy itself: native
discovery, open, whole-view reads compared byte for byte with the fixture
file, end of media, the search engine, preview, selection and a save whose
destination is proven by the platform probe. Only descriptors designating
the attested fixture are ever opened.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.application.models import SourcePhase
from recoverpy.lib.export.models import AddResult, ExportFormat, SaveKind
from recoverpy.lib.search.models import ScanState
from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.storage.models import SourceDescriptor, SourceKind

MIB = 1 << 20
CHUNK = 4 * MIB
RAW_PART = (50 * MIB, 60 * MIB)  # second GPT partition of the fixture
SEARCH = "RECOVERPY-MARKER"


class RouteError(AssertionError):
    pass


def need(condition: bool, message: str) -> None:
    if not condition:
        raise RouteError(message)


def wait(predicate: Callable[[], bool], what: str, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        need(time.monotonic() < deadline, f"timeout: {what}")
        time.sleep(0.02)


def build(platform: str) -> Controller:
    """The production wiring; on Linux loop devices are shown (they are
    hidden from the default list, the fixture is one)."""
    if platform.startswith("linux"):
        from recoverpy.lib.export.service import ExportService
        from recoverpy.lib.platforms.image import ImageBackend
        from recoverpy.lib.platforms.linux.device import LinuxBlockBackend
        from recoverpy.lib.platforms.linux.proof import LinuxStorageProof
        from recoverpy.lib.platforms.posix import PosixDestination
        from recoverpy.lib.storage.service import StorageService

        image = ImageBackend()
        block = LinuxBlockBackend(include_all=True)
        storage = StorageService({image.name: image, block.name: block}, image_backend=image)
        return Controller(
            storage, export=ExportService(PosixDestination()), topology=LinuxStorageProof()
        )
    from recoverpy.bootstrap import build_controller

    return build_controller(platform)


def discover(controller: Controller) -> tuple[SourceDescriptor, ...]:
    need(controller.refresh_sources(), "discovery refused")
    wait(lambda: controller.poll().discovery is not None, "discovery")
    report = controller.poll().discovery
    assert report is not None
    return report.sources


def pick(sources: tuple[SourceDescriptor, ...], match: Callable[[SourceDescriptor], bool], what: str) -> SourceDescriptor:
    found = [s for s in sources if match(s)]
    need(len(found) == 1, f"{what}: {len(found)} candidates")
    return found[0]


def compare_view(controller: Controller, descriptor: SourceDescriptor, expected: bytes) -> dict[str, object]:
    """Open through the storage service and compare the whole view."""
    source = controller._storage.open(descriptor)
    try:
        info = source.info
        need(info.raw and info.size == len(expected), f"size {info.size} != {len(expected)}")
        need(info.logical_sector_size == 512, f"logical sector {info.logical_sector_size}")
        digest = hashlib.sha256()
        for offset in range(0, info.size, CHUNK):
            data = source.read_exact(offset, min(CHUNK, info.size - offset))
            need(data == expected[offset : offset + len(data)], f"bytes differ near {offset}")
            digest.update(data)
        # Unaligned reads inside the view, and the exact end of the media.
        need(source.read_exact(1, 1000) == expected[1:1001], "unaligned read")
        need(source.read_exact(info.size - 7, 7) == expected[-7:], "last bytes")
        need(source.read_at(info.size - 3, 100) == expected[-3:], "read clipped at end")
        try:
            source.read_exact(info.size - 3, 100)
        except StorageError as error:
            need(error.kind in (ErrorKind.OUT_OF_RANGE, ErrorKind.SHORT_READ), f"end: {error.kind}")
        else:
            raise RouteError("read past the end accepted")
        need(source.check_health().value == "valid", "health after reads")
        return {
            "kind": info.kind.value,
            "size": info.size,
            "sha256": digest.hexdigest(),
            "physical_sector": info.physical_sector_size,
        }
    finally:
        source.request_close()
        source.finish_close()


def search_and_save(
    controller: Controller, descriptor: SourceDescriptor, fixture: bytes, markers: dict[str, int], out: Path
) -> dict[str, object]:
    need(controller.open_source(descriptor), "open refused")
    wait(lambda: controller.poll().phase is not SourcePhase.OPENING, "open")
    snapshot = controller.poll()
    need(snapshot.phase is SourcePhase.OPEN, f"open failed: {snapshot.open_error}")
    need(controller.start_search(SEARCH), "search refused")
    wait(lambda: (s := controller.poll()).run is not None and s.run.state.terminal, "scan", 300)
    need(controller.poll().run.state is ScanState.COMPLETED, "scan not completed")
    expected = sorted(offset for name, offset in markers.items() if SEARCH in name)
    rows = []
    number = 0
    while (page := controller.page(number)) is not None and page.rows:
        rows.extend(page.rows)
        number += 1
        if len(rows) >= len(expected) * 4:
            break
    need(sorted(h.offset for h in rows) == expected, f"hits {[h.offset for h in rows]} != {expected}")
    hit = max(rows, key=lambda h: h.offset)
    controller.request_preview(hit.block_index, hit)
    wait(lambda: controller.poll().preview is not None, "preview")
    block = controller.poll().preview.data
    start = hit.block_index * len(block)
    need(block == fixture[start : start + len(block)], "preview bytes")
    need(controller.add_preview_to_selection() is AddResult.ADDED, "add")
    out.mkdir()
    need(controller.save_selection(str(out), ExportFormat.BINARY).value == "started", "save start")
    wait(lambda: controller.poll().save_outcome is not None, "save")
    outcome = controller.poll().save_outcome
    report: dict[str, object] = {"hits": len(rows), "first_save": outcome.kind.value}
    # The fixture file lives on the runner disk that also holds `out`: the
    # probe must never prove them distinct.
    need(outcome.kind is not SaveKind.SAVED, "destination wrongly proven distinct")
    if outcome.confirmation is not None:
        need(not any(out.iterdir()), "file created before consent")
        need(
            controller.save_selection(str(out), ExportFormat.BINARY, consent=outcome.confirmation).value
            == "started",
            "consented save start",
        )
        wait(
            lambda: (o := controller.poll().save_outcome) is not None and o is not outcome,
            "consented save",
        )
        final = controller.poll().save_outcome
        need(final.kind is SaveKind.SAVED, f"consented save: {final.kind}")
        need(Path(final.path).read_bytes() == block, "saved bytes")
        report["relation"] = "unknown"
    else:
        need(outcome.error is not None and outcome.error.kind is ErrorKind.SHARED_STORAGE, "refusal")
        report["relation"] = "shared"
    controller.close_source()
    wait(lambda: controller.poll().phase is SourcePhase.EMPTY, "close")
    return report


def run(platform: str, whole: Callable[[SourceDescriptor], bool], part: Callable[[SourceDescriptor], bool], fixture: Path, markers: dict[str, int], work: Path) -> dict[str, object]:
    data = fixture.read_bytes()
    controller = build(platform)
    try:
        sources = discover(controller)
        disk = pick(sources, whole, "fixture disk")
        partition = pick(sources, part, "fixture raw partition")
        report: dict[str, object] = {
            "disk": compare_view(controller, disk, data),
            "partition": compare_view(controller, partition, data[RAW_PART[0] : RAW_PART[1]]),
        }
        need(report["partition"]["kind"] == SourceKind.PARTITION.value, "partition kind")  # type: ignore[index]
        report["route"] = search_and_save(controller, disk, data, markers, work / "out")
        return report
    finally:
        controller.shutdown()
        controller.wait_idle(30)


def refused(platform: str, whole: Callable[[SourceDescriptor], bool]) -> dict[str, object]:
    """Unprivileged process: the fixture is listed, opening it is refused."""
    controller = build(platform)
    try:
        disk = pick(discover(controller), whole, "fixture disk")
        need(controller.open_source(disk), "open not started")
        wait(lambda: controller.poll().phase is not SourcePhase.OPENING, "open")
        error = controller.poll().open_error
        need(error is not None and error.kind is ErrorKind.ACCESS_DENIED, f"expected denial: {error}")
        return {"access": disk.access.value, "open": error.kind.value}
    finally:
        controller.shutdown()
        controller.wait_idle(30)


if __name__ == "__main__":
    # Unprivileged check: `raw_route.py refused <locator>` (POSIX only).
    need(len(sys.argv) == 3 and sys.argv[1] == "refused", "usage: refused <locator>")
    need(hasattr(os, "geteuid") and os.geteuid() != 0, "must not run as root")
    locator = sys.argv[2]
    print(refused(sys.platform, lambda s: s.locator == locator))
