"""Headless controller route on a real image file (R04 exit criterion).

image -> open -> search -> pause/resume -> preview -> Add -> stop -> close,
with fault injection, without any UI framework.
"""

import threading

import pytest

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.application.models import SourcePhase
from recoverpy.lib.export.models import AddResult
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.search.capture import CaptureRelation
from recoverpy.lib.search.models import RetentionBudget, ScanSettings, ScanState
from recoverpy.lib.search.query import QueryError
from recoverpy.lib.storage.errors import ErrorKind
from recoverpy.lib.storage.models import HealthState
from recoverpy.lib.storage.service import StorageService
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
        controller = Controller(service, settings=SETTINGS, budget=budget)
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
