"""Headless controller route on a real image file (R04 exit criterion).

image -> open -> search -> pause/resume -> preview -> Add -> stop -> close,
with fault injection, without any UI framework.
"""

import os
import threading
from pathlib import Path

import pytest

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.application.models import SaveStart, SourcePhase
from recoverpy.lib.export.models import AddResult, ExportFormat, SaveKind
from recoverpy.lib.export.selection import Selection
from recoverpy.lib.export.service import ExportService
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.platforms.posix import PosixDestination
from recoverpy.lib.platforms.windows.destination import WindowsDestination
from recoverpy.lib.search.capture import CaptureRelation
from recoverpy.lib.search.models import (
    Encoding,
    RetentionBudget,
    ScanSettings,
    ScanState,
)
from recoverpy.lib.search.query import QueryError
from recoverpy.lib.storage.errors import ErrorKind
from recoverpy.lib.storage.models import HealthState
from recoverpy.lib.storage.service import StorageService
from recoverpy.lib.text.text_processing import TextForm
from tests.helpers_wait import wait_until

SETTINGS = ScanSettings(chunk_size=4096, preview_before=8, preview_after=8, preview_cap=16)


class CountingBackend(ImageBackend):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.opens = 0
        self.transports = []

    def open(self, descriptor):
        self.opens += 1
        opened = super().open(descriptor)
        self.transports.append(opened.transport)
        return opened


@pytest.fixture
def setup(tmp_path):
    backend = CountingBackend()
    service = StorageService({"image": backend}, image_backend=backend)
    controllers = []

    def make(data=b"", budget=None, name="disk.img"):
        path = tmp_path / name
        path.write_bytes(data)
        destination = WindowsDestination() if os.name == "nt" else PosixDestination()
        controller = Controller(
            service, export=ExportService(destination), settings=SETTINGS, budget=budget
        )
        controllers.append(controller)
        return controller, path

    yield make, backend
    for controller in controllers:
        controller.shutdown()
        assert controller.wait_idle(10)
        controller.poll()
        assert controller.idle


def opened(controller, path):
    assert controller.open_image(str(path))
    wait_until(lambda: controller.poll().phase is not SourcePhase.OPENING)
    return controller.poll()


def finished(controller):
    wait_until(lambda: (s := controller.poll()).run is not None and s.run.state.terminal)
    return controller.poll()


def test_full_headless_route(setup):
    make, backend = setup
    data = bytearray(b"." * (512 * 32))
    data[512 * 3 + 10 : 512 * 3 + 16] = b"MARKER"
    data[512 * 20 + 500 : 512 * 20 + 506] = b"MARKER"
    controller, path = make(bytes(data))
    image_bytes = path.read_bytes()

    snapshot = opened(controller, path)
    assert snapshot.phase is SourcePhase.OPEN and snapshot.health is HealthState.VALID
    assert snapshot.source is not None and snapshot.source.size == len(data)
    assert snapshot.can_search

    with pytest.raises(QueryError):
        controller.start_search("   ")
    assert controller.start_search("MARKER")
    assert not controller.start_search("MARKER")  # one run at a time
    controller.pause()
    controller.resume()
    snapshot = finished(controller)
    assert snapshot.run is not None and snapshot.run.state is ScanState.COMPLETED
    assert snapshot.run.progress == 100
    page = controller.page(0)
    assert page is not None and [h.block_index for h in page.rows] == [3, 20]

    hit = page.rows[1]
    ticket = controller.request_preview(hit.block_index, hit)
    assert ticket is not None
    assert controller.add_preview_to_selection() is AddResult.UNAVAILABLE  # not loaded yet
    wait_until(lambda: controller.poll().preview is not None)
    preview = controller.poll().preview
    assert preview is not None and preview.ticket == ticket
    assert preview.data == bytes(data[512 * 20 : 512 * 21])
    assert preview.comparison is not None
    assert preview.comparison.anchor is CaptureRelation.FULL_EQUAL

    assert controller.add_preview_to_selection() is AddResult.ADDED
    assert controller.add_preview_to_selection() is AddResult.ALREADY_SELECTED
    assert controller.poll().selection.count == 1

    # A second search on the same session reuses the same handle.
    assert controller.start_search("nothing-here")
    assert finished(controller).run.counters.admitted == 0
    assert backend.opens == 1

    controller.close_source()
    assert controller.poll().phase in (SourcePhase.CLOSING, SourcePhase.EMPTY)
    wait_until(lambda: controller.poll().phase is SourcePhase.EMPTY)
    assert controller.idle and backend.transports[0]._closed
    # The selection survives the close; the source file is untouched.
    assert controller.poll().selection.count == 1
    assert path.read_bytes() == image_bytes


def test_latest_preview_wins_and_stale_replies_are_ignored(setup):
    make, _ = setup
    data = bytes(range(256)) * 64
    controller, path = make(data)
    opened(controller, path)
    tickets = [controller.request_preview(i) for i in range(10)]
    wait_until(lambda: controller.poll().preview is not None)
    preview = controller.poll().preview
    assert preview.ticket == tickets[-1] and preview.block_index == 9
    assert controller.request_preview(10_000) is None  # outside the source


def test_open_failure_is_reported_and_a_new_open_is_allowed(setup, tmp_path):
    make, _ = setup
    controller, _ = make()
    snapshot = opened(controller, tmp_path / "missing.img")
    assert snapshot.phase is SourcePhase.FAILED
    assert snapshot.open_error is not None and snapshot.open_error.kind is ErrorKind.NOT_FOUND
    assert "missing" not in str(snapshot.open_error)
    assert opened(controller, tmp_path / "disk.img").phase is SourcePhase.OPEN


def test_second_open_is_refused_while_a_source_is_active(setup):
    make, _ = setup
    controller, path = make(b"abc")
    opened(controller, path)
    assert not controller.open_image(str(path))


def test_close_during_a_limited_scan_never_blocks_and_closes_once(setup):
    make, backend = setup
    controller, path = make(b"A" * (512 * 64), budget=RetentionBudget(3, 1 << 20, 1))
    opened(controller, path)
    controller.start_search("A")
    wait_until(lambda: controller.poll().run.state is ScanState.PAUSED_LIMIT)
    controller.close_source()  # must return immediately
    wait_until(lambda: controller.poll().phase is SourcePhase.EMPTY)
    assert controller.poll().run.state is ScanState.CANCELLED
    assert backend.transports[0]._closed and controller.idle


def test_close_while_opening_closes_the_late_session(setup, monkeypatch):
    make, backend = setup
    controller, path = make(b"abc")
    release = threading.Event()
    original = backend.open

    def slow_open(descriptor):
        assert release.wait(5)
        return original(descriptor)

    monkeypatch.setattr(backend, "open", slow_open)
    assert controller.open_image(str(path))
    controller.close_source()
    release.set()
    wait_until(lambda: controller.poll().phase is SourcePhase.EMPTY)
    assert controller.wait_idle(5)
    assert backend.transports and backend.transports[0]._closed


def test_source_change_invalidates_search_preview_and_add(setup):
    make, _ = setup
    controller, path = make(b"A" * (512 * 64), budget=RetentionBudget(3, 1 << 20, 1))
    opened(controller, path)
    controller.request_preview(0)
    wait_until(lambda: controller.poll().preview is not None)
    controller.start_search("A")
    wait_until(lambda: controller.poll().run.state is ScanState.PAUSED_LIMIT)
    with open(path, "ab") as handle:
        handle.write(b"B")
    controller.request_preview(1)  # the inspector read notices nothing yet...
    wait_until(lambda: not controller._preview_worker.busy)
    # ...until a forced check at a frontier (here: the scan end after release).
    controller._source.check_health(role="preview")
    snapshot = controller.poll()
    assert snapshot.health is HealthState.SOURCE_CHANGED
    assert snapshot.preview is None and not snapshot.can_search
    assert controller.add_preview_to_selection() is AddResult.UNAVAILABLE
    assert controller.request_preview(0) is None
    snapshot = finished(controller)
    assert snapshot.run.state in (ScanState.CANCELLED, ScanState.FAILED)
    assert snapshot.run.counters.admitted == 3


def test_shutdown_is_idempotent_and_refuses_new_work(setup):
    make, _ = setup
    controller, path = make(b"abc")
    opened(controller, path)
    controller.shutdown()
    controller.shutdown()
    assert not controller.start_search("a")
    assert controller.wait_idle(5)
    controller.poll()
    assert controller.idle and not controller.open_image(str(path))


def test_blocked_native_read_never_blocks_the_caller(setup):
    make, backend = setup
    controller, path = make(b"A" * 4096)
    entered, release = threading.Event(), threading.Event()
    original = backend.open

    def gated_open(descriptor):
        opened_transport = original(descriptor)
        transport = opened_transport.transport
        real_read = transport.read_native

        def blocking_read(offset, length):
            entered.set()
            assert release.wait(10)
            return real_read(offset, length)

        transport.read_native = blocking_read
        return opened_transport

    backend.open = gated_open
    opened(controller, path)
    controller.start_search("A")
    assert entered.wait(5)
    controller.close_source()  # returns while the read is still in flight
    controller.stop()
    for _ in range(20):
        snapshot = controller.poll()
        assert snapshot.phase is SourcePhase.CLOSING
        assert not backend.transports[0]._closed  # never closed under a read
    assert not controller.idle
    release.set()
    wait_until(lambda: controller.poll().phase is SourcePhase.EMPTY)
    assert backend.transports[0]._closed and controller.idle


def _select_blocks(controller, indexes):
    for index in indexes:
        controller.request_preview(index)
        wait_until(
            lambda i=index: (p := controller.poll().preview) is not None and p.block_index == i
        )
        assert controller.add_preview_to_selection() is AddResult.ADDED


def test_save_selection_binary_exact_then_selection_reset(setup, tmp_path):
    make, _ = setup
    data = bytes(range(256)) * 8  # 4 blocks of 512
    controller, path = make(data)
    opened(controller, path)
    assert controller.save_selection(str(tmp_path), ExportFormat.BINARY) is SaveStart.EMPTY
    _select_blocks(controller, [2, 1])
    out = tmp_path / "out"
    out.mkdir()
    assert controller.save_selection(str(out), ExportFormat.BINARY) is SaveStart.STARTED
    assert controller.save_selection(str(out), ExportFormat.BINARY) is SaveStart.BUSY
    wait_until(lambda: controller.poll().save_outcome is not None)
    outcome = controller.poll().save_outcome
    assert outcome.kind is SaveKind.SAVED and outcome.written == 1024
    assert Path(outcome.path).read_bytes() == data[512:1536]
    assert controller.poll().selection.count == 0  # reset only after SAVED
    assert path.read_bytes() == data


def test_failed_save_keeps_the_selection(setup, tmp_path):
    make, _ = setup
    controller, path = make(b"x" * 2048)
    opened(controller, path)
    _select_blocks(controller, [0, 2])  # not contiguous
    assert controller.save_selection(str(tmp_path), ExportFormat.BINARY) is SaveStart.STARTED
    wait_until(lambda: controller.poll().save_outcome is not None)
    snapshot = controller.poll()
    assert snapshot.save_outcome.kind is SaveKind.NOT_CREATED
    assert snapshot.selection.count == 2
    assert controller.save_selection(str(tmp_path / "missing"), ExportFormat.TEXT) is SaveStart.STARTED
    wait_until(lambda: controller.poll().save_outcome is not None)
    assert controller.poll().save_outcome.kind is SaveKind.NOT_CREATED
    assert controller.poll().selection.count == 2


def test_discovery_is_coalesced_and_off_thread(setup):
    make, _ = setup
    controller, _ = make()
    for _ in range(5):
        assert controller.refresh_sources()
    wait_until(lambda: controller.poll().discovery is not None)
    report = controller.poll().discovery
    assert report.sources == () and report.complete


def test_a_utf16_search_finds_text_at_an_odd_offset_and_saves_it_as_text(setup, tmp_path):
    make, _ = setup
    secret = "Mot de passe: été".encode("utf-16-le")
    data = bytearray(b"\x00" * (512 * 8))
    data[512 * 5 + 101 : 512 * 5 + 101 + len(secret)] = secret  # odd offset
    controller, path = make(bytes(data))
    opened(controller, path)
    assert controller.start_search("passe", encoding=Encoding.UTF16LE)
    snapshot = finished(controller)
    assert snapshot.run is not None and snapshot.run.state is ScanState.COMPLETED
    page = controller.page(0)
    assert page is not None and len(page.rows) == 1
    hit = page.rows[0]
    assert hit.offset == 512 * 5 + 101 + 2 * len("Mot de ")
    controller.request_preview(hit.block_index, hit)
    wait_until(lambda: controller.poll().preview is not None)
    preview = controller.poll().preview
    assert preview is not None and preview.form == TextForm("utf-16-le", 2, 1)
    assert controller.add_preview_to_selection() is AddResult.ADDED
    # Navigating to another block keeps the parity of the hit.
    controller.request_preview(hit.block_index + 1)
    wait_until(lambda: (p := controller.poll().preview) is not None and p.block_index == 6)
    assert controller.poll().preview.form == TextForm("utf-16-le", 2, 1)
    out = tmp_path / "out"
    out.mkdir()
    assert controller.save_selection(str(out), ExportFormat.TEXT) is SaveStart.STARTED
    wait_until(lambda: controller.poll().save_outcome is not None)
    outcome = controller.poll().save_outcome
    assert outcome.kind is SaveKind.SAVED
    assert "Mot de passe: été" in Path(outcome.path).read_text(encoding="utf-8")
    # A normal (UTF-8) search does not see UTF-16 text.
    assert controller.start_search("passe")
    assert finished(controller).run.counters.admitted == 0


def _around(controller, index):
    controller.request_preview(index)
    wait_until(lambda: controller.poll().preview is not None)
    assert controller.request_surroundings()
    wait_until(lambda: controller.poll().surroundings is not None)
    return controller.poll().surroundings


def test_a_whole_text_file_is_selected_then_unselected(setup):
    make, _ = setup
    text = b"".join(b"line %06d of the file\n" % n for n in range(1800))  # 80 blocks
    data = bytes(512 * 5) + text + bytes(512 * 9)
    controller, path = make(data)
    opened(controller, path)
    assert not controller.request_surroundings()  # no block is shown
    assert controller.add_surroundings_to_selection() is AddResult.UNAVAILABLE
    last = 5 + (len(text) - 1) // 512

    assert _around(controller, 40).indexes == range(5, last + 1)
    assert not controller.surroundings_are_selected()
    assert controller.add_surroundings_to_selection() is AddResult.ADDED
    assert controller.surroundings_are_selected() and controller.preview_is_selected()
    blocks = controller.selection.blocks()
    assert b"".join(block.data for block in blocks).rstrip(b"\0") == text
    assert [block.offset for block in blocks] == [i * 512 for i in range(5, last + 1)]
    assert controller.poll().selection.contiguous

    assert controller.remove_surroundings_from_selection()
    assert controller.poll().selection.count == 0
    assert not controller.remove_surroundings_from_selection()


def test_moving_to_another_block_forgets_the_file_being_looked_for(setup):
    make, _ = setup
    controller, path = make(b"some text\n" * 5000)
    opened(controller, path)
    controller.request_preview(3)
    wait_until(lambda: controller.poll().preview is not None)
    assert controller.request_surroundings()
    controller.request_preview(9)
    wait_until(lambda: (p := controller.poll().preview) is not None and p.block_index == 9)
    assert controller.poll().surroundings is None
    assert controller.add_surroundings_to_selection() is AddResult.UNAVAILABLE


def test_a_file_larger_than_the_selection_is_cut_and_said(setup):
    make, _ = setup
    controller, path = make(b"some text\n" * 5000)
    controller.selection = Selection(max_bytes=512 * 10)
    opened(controller, path)
    around = _around(controller, 40)
    assert around.limited and len(around.blocks) == 10
    assert controller.add_surroundings_to_selection() is AddResult.ADDED
    again = _around(controller, 80)
    assert again.limited and again.indexes == range(80, 81)
    assert controller.add_surroundings_to_selection() is AddResult.OVER_BUDGET
