"""ScanRun over the real storage stack (real files, real session)."""

import random
import threading

import pytest

from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.search.engine import ScanRun
from recoverpy.lib.search.models import RetentionBudget, ScanSettings, ScanState
from recoverpy.lib.search.query import parse_query
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.service import StorageService
from tests.helpers_wait import wait_until
from tests.unit.search.test_scanner import oracle

SETTINGS = ScanSettings(chunk_size=4096, preview_before=16, preview_after=16, preview_cap=32)


@pytest.fixture
def open_image(tmp_path):
    sources = []
    backend = ImageBackend()
    service = StorageService({"image": backend}, image_backend=backend)

    def factory(data: bytes):
        path = tmp_path / f"disk{len(sources)}.img"
        path.write_bytes(data)
        source = service.open(service.describe_image(str(path), 1))
        sources.append(source)
        return source

    yield factory
    for source in sources:
        source.request_close()
        source.finish_close()


def collect(run, timeout=20):
    rows = []
    wait_until(lambda: run.poll().state.terminal, timeout)
    page = 0
    while True:
        chunk = run.pipe.page(page).rows
        if not chunk:
            break
        rows.extend(chunk)
        page += 1
    return run.poll(), rows


def make_data(seed=7, size=200_000, marker=b"MARKER"):
    rng = random.Random(seed)
    data = bytearray(rng.randbytes(size))
    for _ in range(40):
        position = rng.randrange(size - len(marker))
        data[position : position + len(marker)] = marker
    return bytes(data)


def test_completed_scan_matches_the_oracle(open_image):
    data = make_data()
    source = open_image(data)
    run = ScanRun(source, parse_query("MARKER"), run_id=1, settings=SETTINGS)
    run.start()
    snapshot, rows = collect(run)
    assert snapshot.state is ScanState.COMPLETED and snapshot.error is None
    assert snapshot.progress == 100 and snapshot.frontier == len(data)
    assert rows == oracle(data, b"MARKER", 512, 16, 16, 32)
    assert run.join(5)


def test_progress_never_reaches_100_before_completion(open_image):
    source = open_image(make_data())
    run = ScanRun(source, parse_query("MARKER"), run_id=1, settings=SETTINGS)
    run.pause()
    run.start()
    wait_until(lambda: run.poll().state is ScanState.PAUSED)
    assert run.poll().progress < 100
    run.resume()
    snapshot, _ = collect(run)
    assert snapshot.progress == 100


def test_paused_scan_holds_no_lease(open_image):
    data = make_data()
    source = open_image(data)
    run = ScanRun(source, parse_query("MARKER"), run_id=1, settings=SETTINGS)
    # Paused before starting: a fast runner could otherwise finish first.
    run.pause()
    run.start()
    wait_until(lambda: run.poll().state is ScanState.PAUSED)
    # A preview read succeeds while the scan is paused.
    result = []
    reader = threading.Thread(target=lambda: result.append(source.read_at(0, 512, role="preview")))
    reader.start()
    reader.join(5)
    assert result == [data[:512]]
    run.stop()
    snapshot, _ = collect(run)
    assert snapshot.state is ScanState.CANCELLED


def test_stop_while_limited_keeps_results_and_cancels(open_image):
    data = b"A" * (512 * 64)  # one hit per block: 64 candidates
    source = open_image(data)
    budget = RetentionBudget(max_items=5, max_bytes=1 << 20, queue_size=2)
    run = ScanRun(source, parse_query("A"), run_id=1, settings=SETTINGS, budget=budget)
    run.start()
    wait_until(lambda: run.poll().state is ScanState.PAUSED_LIMIT)
    counters = run.poll().counters
    assert counters.admitted == 5 and counters.retained == 5
    run.stop()
    snapshot, rows = collect(run)
    assert snapshot.state is ScanState.CANCELLED and len(rows) == 5
    assert snapshot.progress < 100


def test_released_lot_lets_the_scan_complete(open_image):
    data = b"A" * (512 * 12)
    source = open_image(data)
    budget = RetentionBudget(max_items=5, max_bytes=1 << 20, queue_size=2)
    run = ScanRun(source, parse_query("A"), run_id=1, settings=SETTINGS, budget=budget)
    run.start()
    released = 0

    def step():
        nonlocal released
        snapshot = run.poll()
        if snapshot.state is ScanState.PAUSED_LIMIT and run.pipe.discard_lot(
            snapshot.retention_epoch, confirmed=True
        ):
            released += 1
        return snapshot.state.terminal

    wait_until(step)
    snapshot = run.poll()
    assert snapshot.state is ScanState.COMPLETED and released == 2
    assert snapshot.counters.admitted == 12 and snapshot.counters.discarded == 10


def test_stop_before_any_window(open_image):
    source = open_image(make_data())
    run = ScanRun(source, parse_query("MARKER"), run_id=1, settings=SETTINGS)
    run.stop()
    run.start()
    snapshot, rows = collect(run)
    assert snapshot.state is ScanState.CANCELLED and rows == []


class FaultySession:
    """Delegating session whose reads fail after `fail_after` windows."""

    def __init__(self, inner, fail_after, error):
        self._inner = inner
        self._left = fail_after
        self._error = error
        self.info = inner.info

    @property
    def health(self):
        return self._inner.health

    def check_health(self):
        return self._inner.check_health()

    def read_at(self, *args, **kwargs):
        return self._inner.read_at(*args, **kwargs)

    def read_exact(self, offset, length, checkpoint=lambda: None, **kwargs):
        if self._left == 0:
            raise self._error
        self._left -= 1
        return self._inner.read_exact(offset, length, checkpoint, **kwargs)


def test_read_fault_fails_the_run_and_keeps_admitted_results(open_image):
    data = b"A" * (512 * 40)
    source = open_image(data)
    faulty = FaultySession(source, 2, StorageError(ErrorKind.READ_ERROR, Stage.READ))
    run = ScanRun(faulty, parse_query("A"), run_id=1, settings=SETTINGS)  # type: ignore[arg-type]
    run.start()
    snapshot, rows = collect(run)
    assert snapshot.state is ScanState.FAILED
    assert snapshot.error is not None and snapshot.error.kind is ErrorKind.READ_ERROR
    assert len(rows) == 16 and snapshot.frontier == 8192 and snapshot.progress < 100


def test_unexpected_exception_is_a_typed_failure(open_image):
    source = open_image(b"A" * 2048)
    faulty = FaultySession(source, 0, ZeroDivisionError("boom secret"))
    run = ScanRun(faulty, parse_query("A"), run_id=1, settings=SETTINGS)  # type: ignore[arg-type]
    run.start()
    snapshot, _ = collect(run)
    assert snapshot.state is ScanState.FAILED
    assert snapshot.error is not None and "secret" not in str(snapshot.error)


def test_source_change_during_scan_fails_and_blocks_admission(open_image, tmp_path):
    data = b"A" * (512 * 40)
    source = open_image(data)
    run = ScanRun(source, parse_query("A"), run_id=1, settings=SETTINGS,
                  budget=RetentionBudget(max_items=3, max_bytes=1 << 20, queue_size=1))
    run.start()
    wait_until(lambda: run.poll().state is ScanState.PAUSED_LIMIT)
    with open(tmp_path / "disk0.img", "ab") as handle:
        handle.write(b"B")
    source.check_health(role="preview")  # e.g. the inspector notices the change
    assert run.pipe.discard_lot(run.poll().retention_epoch, confirmed=True)
    snapshot, _ = collect(run)
    assert snapshot.state is ScanState.FAILED
    assert snapshot.error is not None and snapshot.error.kind is ErrorKind.SOURCE_CHANGED
    assert snapshot.counters.admitted == 3  # nothing admitted after the invalidation


def test_cancel_after_completion_keeps_completed(open_image):
    source = open_image(b"xyz")
    run = ScanRun(source, parse_query("A"), run_id=1, settings=SETTINGS)
    run.start()
    snapshot, _ = collect(run)
    run.stop()
    assert run.poll().state is ScanState.COMPLETED is snapshot.state


def test_empty_source_completes(open_image):
    source = open_image(b"")
    run = ScanRun(source, parse_query("A"), run_id=1, settings=SETTINGS)
    run.start()
    snapshot, rows = collect(run)
    assert snapshot.state is ScanState.COMPLETED and rows == [] and snapshot.progress == 100


class BadSectorSession(FaultySession):
    """Delegating session whose reads touching `bad` bytes fail with EIO."""

    def __init__(self, inner, bad):
        super().__init__(inner, -1, None)
        self._bad = bad
        self.checks = 0

    def check_health(self):
        self.checks += 1
        return self._inner.check_health()

    def read_exact(self, offset, length, checkpoint=lambda: None, **kwargs):
        if any(offset < end and start < offset + length for start, end in self._bad):
            raise StorageError(ErrorKind.READ_ERROR, Stage.READ, offset=offset)
        return self._inner.read_exact(offset, length, checkpoint, **kwargs)


def test_skipping_unreadable_ranges_completes_with_the_gaps(open_image):
    data = (b"A" * 511 + b"\n") * 40
    source = open_image(data)
    faulty = BadSectorSession(source, [(5000, 5001), (9000, 9300)])
    run = ScanRun(
        faulty, parse_query("A"), run_id=1, settings=SETTINGS, skip_unreadable=True  # type: ignore[arg-type]
    )
    run.start()
    snapshot, rows = collect(run)
    assert snapshot.state is ScanState.COMPLETED_WITH_GAPS and snapshot.error is None
    assert snapshot.progress == 100 and snapshot.frontier == len(data)
    unreadable = snapshot.unreadable
    assert unreadable is not None
    # One 512-byte unit around 5000, two adjacent ones (merged) around 9000.
    assert [(g.start, g.end) for g in unreadable.gaps] == [(4608, 5120), (8704, 9728)]
    assert unreadable.unreadable_bytes == 512 * 3
    assert len(rows) == 40 - 3 and faulty.checks >= unreadable.read_errors
    assert all(not (4608 <= row.offset < 5120 or 8704 <= row.offset < 9728) for row in rows)


def test_without_gap_a_skipping_run_is_a_normal_completion(open_image):
    data = make_data()
    run = ScanRun(open_image(data), parse_query("MARKER"), run_id=1, settings=SETTINGS, skip_unreadable=True)
    run.start()
    snapshot, rows = collect(run)
    assert snapshot.state is ScanState.COMPLETED
    assert snapshot.unreadable is not None and snapshot.unreadable.read_errors == 0
    assert rows == oracle(data, b"MARKER", 512, 16, 16, 32)


def test_a_stop_during_isolation_keeps_the_read_error(open_image):
    source = open_image(b"A" * 8192)
    faulty = BadSectorSession(source, [(0, 1)])
    run = ScanRun(faulty, parse_query("A"), run_id=1, settings=SETTINGS, skip_unreadable=True)  # type: ignore[arg-type]
    run.stop()  # requested before the error is confirmed
    with pytest.raises(StorageError) as caught:
        run._confirm_read_error(StorageError(ErrorKind.READ_ERROR, Stage.READ))
    assert caught.value.kind is ErrorKind.READ_ERROR


def test_multi_line_query_cannot_skip_unreadable_ranges(open_image):
    with pytest.raises(ValueError):
        ScanRun(open_image(b"A"), parse_query("A\nB"), run_id=1, skip_unreadable=True)
