import threading

import pytest

from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.geometry import View
from recoverpy.lib.storage.models import (
    HealthState,
    Observation,
    OpenedInfo,
    SourceKind,
)
from recoverpy.lib.storage.session import OpenedSource

DATA = bytes(range(256)) * 4
BASE = Observation((1, 1), (len(DATA),))
TIMEOUT = 5


class FakeTransport:
    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.closed = 0
        self.observation = BASE
        self.read_error: Exception | None = None

    def read_native(self, offset, length):
        self.entered.set()
        assert self.release.wait(TIMEOUT)
        assert self.closed == 0, "read after close"
        if self.read_error is not None:
            raise self.read_error
        return DATA[offset : offset + length]

    def observe(self):
        return self.observation

    def close(self):
        self.closed += 1


def _session(transport):
    info = OpenedInfo(1, "image-1-1", SourceKind.IMAGE, View(len(DATA), 0, len(DATA)), 512, BASE)
    return OpenedSource(info, transport)


def test_reads_are_relative_and_clipped():
    source = _session(FakeTransport())
    assert source.read_at(1000, 100) == DATA[1000:]
    assert source.read_at(len(DATA), 5) == b""
    with pytest.raises(StorageError):
        source.read_exact(1000, 100)


def test_close_waits_for_the_in_flight_read_and_closes_once():
    transport = FakeTransport()
    transport.release.clear()
    source = _session(transport)
    results = []
    reader = threading.Thread(target=lambda: results.append(source.read_at(0, 10)))
    reader.start()
    assert transport.entered.wait(TIMEOUT)

    source.request_close()
    closer = threading.Thread(target=source.finish_close)
    closer.start()
    closer.join(0.2)
    assert closer.is_alive() and transport.closed == 0  # never closed under a read

    transport.release.set()
    reader.join(TIMEOUT)
    closer.join(TIMEOUT)
    assert results == [DATA[:10]]
    assert transport.closed == 1 and source.closed

    with pytest.raises(StorageError) as info:
        source.read_at(0, 1)
    assert info.value.kind is ErrorKind.SESSION_CLOSED
    with pytest.raises(RuntimeError):
        source.finish_close()


def test_waiting_lease_is_refused_once_close_is_requested():
    transport = FakeTransport()
    transport.release.clear()
    source = _session(transport)
    first = threading.Thread(target=lambda: source.read_at(0, 1))
    first.start()
    assert transport.entered.wait(TIMEOUT)
    outcome = []

    def second():
        try:
            source.read_at(0, 1)
            outcome.append("read")
        except StorageError as error:
            outcome.append(error.kind)

    waiter = threading.Thread(target=second)
    waiter.start()
    source.request_close()
    waiter.join(TIMEOUT)
    transport.release.set()
    first.join(TIMEOUT)
    assert outcome == [ErrorKind.SESSION_CLOSED]


def test_detected_change_blocks_every_later_read():
    transport = FakeTransport()
    source = _session(transport)
    assert source.check_health() is HealthState.VALID
    transport.observation = Observation((1, 1), (len(DATA) + 1,))
    assert source.check_health() is HealthState.SOURCE_CHANGED
    assert source.epoch == 1
    with pytest.raises(StorageError) as info:
        source.read_at(0, 1)
    assert info.value.kind is ErrorKind.SOURCE_CHANGED


def test_device_disappearing_during_read_invalidates_the_session():
    transport = FakeTransport()
    transport.read_error = StorageError(ErrorKind.NO_MEDIA, Stage.READ)
    source = _session(transport)
    with pytest.raises(StorageError):
        source.read_at(0, 1)
    assert source.health is HealthState.SOURCE_REMOVED


def test_close_failure_is_recorded_not_retried():
    transport = FakeTransport()

    def failing_close():
        transport.closed += 1
        raise OSError(5, "boom")

    transport.close = failing_close  # type: ignore[method-assign]
    source = _session(transport)
    source.request_close()
    source.finish_close()
    assert transport.closed == 1
    assert source.close_error is not None and source.close_error.kind is ErrorKind.CLOSE_ERROR
    assert source.closed


def test_health_state_stays_readable_while_an_observation_blocks():
    transport = FakeTransport()
    entered, release = threading.Event(), threading.Event()

    def slow_observe():
        entered.set()
        assert release.wait(TIMEOUT)
        return BASE

    transport.observe = slow_observe  # type: ignore[method-assign]
    source = _session(transport)
    checker = threading.Thread(target=source.check_health)
    checker.start()
    assert entered.wait(TIMEOUT)
    # The UI thread may read the state while a native observation is in flight.
    reader = threading.Thread(target=lambda: source.health)
    reader.start()
    reader.join(1)
    assert not reader.is_alive()
    release.set()
    checker.join(TIMEOUT)


def test_waiting_roles_alternate_instead_of_starving():
    transport = FakeTransport()
    source = _session(transport)
    order: list[str] = []
    gate = threading.Event()
    hold = source.lease("scan")
    hold.__enter__()  # the scan owns the transport

    def worker(role):
        gate.wait(TIMEOUT)
        with source.lease(role):
            order.append(role)

    preview = threading.Thread(target=worker, args=("preview",))
    scan = threading.Thread(target=worker, args=("scan",))
    preview.start()
    scan.start()
    gate.set()
    # Both roles are now waiting; the scan just released after itself.
    deadline = threading.Event()
    while source._waiting["preview"] + source._waiting["scan"] < 2 and not deadline.wait(0.01):
        pass
    hold.__exit__(None, None, None)
    preview.join(TIMEOUT)
    scan.join(TIMEOUT)
    assert order == ["preview", "scan"]


def _failing(observations, kind=ErrorKind.READ_ERROR):
    """A session whose reads fail, and what it sees of the source each time."""
    transport = FakeTransport()
    transport.read_error = StorageError(kind, Stage.READ, offset=0, length=512)
    seen = iter(observations)

    def observe():
        found = next(seen)
        if isinstance(found, Exception):
            raise found
        return found

    transport.observe = observe
    waits = []
    info = OpenedInfo(1, "image-1-1", SourceKind.IMAGE, View(len(DATA), 0, len(DATA)), 512, BASE)
    return OpenedSource(info, transport, wait=waits.append), waits


@pytest.mark.parametrize("kind", [ErrorKind.READ_ERROR, ErrorKind.SHORT_READ])
@pytest.mark.parametrize("answers_first", [0, 1])
def test_a_read_that_fails_because_the_disk_was_unplugged_says_so(answers_first, kind):
    gone = StorageError(ErrorKind.NO_MEDIA, Stage.IDENTITY)
    source, waits = _failing([*[BASE] * answers_first, gone], kind)
    with pytest.raises(StorageError) as raised:
        source.read_exact(0, 512)
    assert raised.value.kind is ErrorKind.SOURCE_REMOVED
    assert source.health is HealthState.SOURCE_REMOVED
    assert len(waits) == answers_first


def test_a_bad_sector_stays_a_read_error_and_is_waited_for_once():
    source, waits = _failing([BASE] * 9)
    for _ in range(3):
        with pytest.raises(StorageError) as raised:
            source.read_exact(0, 512)
        assert raised.value.kind is ErrorKind.READ_ERROR
    assert source.health is HealthState.VALID
    assert len(waits) == 1
