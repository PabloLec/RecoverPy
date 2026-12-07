import threading

from recoverpy.lib.application.workers import HandoffState, LatestWorker, OpenHandoff
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from tests.helpers_wait import wait_until


class Resource:
    def __init__(self):
        self.closed = 0


def test_claimed_resource_belongs_to_the_claimer():
    resource = Resource()
    handoff = OpenHandoff(lambda: resource, lambda r: setattr(r, "closed", r.closed + 1))
    wait_until(lambda: handoff.state is HandoffState.READY)
    assert handoff.claim() is resource
    assert handoff.claim() is None
    assert not handoff.abandon()
    assert handoff.join(5) and resource.closed == 0


def test_abandon_while_opening_closes_the_late_success_once():
    release = threading.Event()
    resource = Resource()

    def slow_open():
        assert release.wait(5)
        return resource

    handoff = OpenHandoff(slow_open, lambda r: setattr(r, "closed", r.closed + 1))
    assert handoff.abandon()
    release.set()
    assert handoff.join(5)
    assert resource.closed == 1 and handoff.claim() is None


def test_abandon_after_ready_closes_off_the_caller_thread():
    resource = Resource()
    closers = []

    def close(r):
        closers.append(threading.current_thread().name)
        r.closed += 1

    handoff = OpenHandoff(lambda: resource, close)
    wait_until(lambda: handoff.state is HandoffState.READY)
    assert handoff.abandon()
    assert handoff.join(5)
    assert resource.closed == 1 and closers == ["recoverpy-open-close"]


def test_failed_open_keeps_the_typed_error():
    def failing():
        raise StorageError(ErrorKind.ACCESS_DENIED, Stage.OPEN)

    handoff = OpenHandoff(failing, lambda r: None)
    assert handoff.join(5)
    assert handoff.state is HandoffState.FAILED
    assert handoff.error is not None and handoff.error.kind is ErrorKind.ACCESS_DENIED


def test_latest_worker_serves_only_the_newest_pending_request():
    started, release = threading.Event(), threading.Event()
    served = []

    def operation(value, stop):
        served.append(value)
        if value == "A":
            started.set()
            assert release.wait(5)
        return value.lower()

    worker = LatestWorker(operation, name="test-latest")
    replies = []

    def newest_reply():
        reply = worker.poll()
        if reply is not None:
            replies.append(reply)
        return bool(replies)

    try:
        worker.submit("A")
        assert started.wait(5)
        tickets = [worker.submit(value) for value in "BCD"]
        release.set()
        wait_until(newest_reply)
    finally:
        worker.request_stop()
        assert worker.join(5)
    # "A" was running; B and C were replaced by D; A's reply is stale.
    assert served == ["A", "D"]
    assert [(r.ticket, r.value) for r in replies] == [(tickets[-1], "d")]


def test_latest_worker_stale_reply_is_dropped_and_errors_are_typed():
    worker = LatestWorker(lambda value, stop: 1 / value, name="test-latest")
    try:
        ticket = worker.submit(0)
        wait_until(lambda: not worker.busy)
        reply = worker.poll()
        assert reply is not None and reply.ticket == ticket
        assert reply.error is not None and reply.error.kind is ErrorKind.NATIVE_ERROR
        worker.submit(1)
        worker.invalidate()
        wait_until(lambda: not worker.busy)
        assert worker.poll() is None
    finally:
        worker.request_stop()
        assert worker.join(5)
    assert worker.submit(2) is None
