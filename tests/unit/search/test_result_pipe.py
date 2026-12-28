"""Admission of the results: budgets, stop, counters and clearing."""

import random
import threading
from time import monotonic, sleep

import pytest

from recoverpy.lib.search.models import Hit, RetentionBudget, ScanState
from recoverpy.lib.search.result_pipe import Admission, ResultPipe


def hit(i, size=1):
    return Hit(i, i, i, bytes([i % 256]) * size)


def produce(pipe, hits, guard=lambda: True):
    outcome = ScanState.COMPLETED
    try:
        for h in hits:
            admission = pipe.put(h, guard)
            if admission is not Admission.ADMITTED:
                outcome = ScanState.CANCELLED if admission is Admission.STOPPED else ScanState.FAILED
                break
    finally:
        pipe.finish(outcome)


def start(pipe, hits, guard=lambda: True):
    thread = threading.Thread(target=produce, args=(pipe, hits, guard))
    thread.start()
    return thread


def test_randomized_budgets_lots_and_resume():
    rng = random.Random(165)
    for _ in range(120):
        hits = [hit(j, rng.randrange(0, 51)) for j in range(rng.randrange(0, 70))]
        pipe = ResultPipe(RetentionBudget(rng.randrange(2, 10), rng.randrange(480, 1800), rng.randrange(1, 4)))
        thread = start(pipe, hits)
        recovered, deadline = [], monotonic() + 5
        try:
            while True:
                pipe.drain(rng.randrange(1, 5))
                pipe.counters()
                final = pipe.final()
                if final is not None:
                    assert final == (ScanState.COMPLETED, None)
                    recovered += pipe.page(0).rows
                    break
                if pipe.limit_reached:
                    epoch = pipe.retention_epoch
                    before = list(pipe.page(0, 200).rows)
                    assert not pipe.discard_lot(epoch, confirmed=False)
                    if pipe.discard_lot(epoch, confirmed=True):
                        recovered += before
                        assert not pipe.discard_lot(epoch, confirmed=True)  # stale double click
                assert monotonic() < deadline, "deadlock"
                sleep(rng.random() * 0.001)
            assert recovered == hits
            assert pipe.peak_items <= pipe.budget.max_items
            assert pipe.peak_bytes <= pipe.budget.max_bytes
        finally:
            pipe.cancel()
            thread.join(5)
            assert not thread.is_alive()


def test_stop_at_the_limit_keeps_the_retained_lot():
    for _ in range(30):
        pipe = ResultPipe(RetentionBudget(3, 1024, 2))
        hits = [hit(j) for j in range(100)]
        thread = start(pipe, hits)
        deadline = monotonic() + 5
        try:
            while not pipe.limit_reached:
                pipe.drain(2)
                assert monotonic() < deadline
                sleep(0.001)
            pipe.drain(3)
            assert pipe.final() is None and pipe.counters().admitted == 3
            pipe.cancel()
            thread.join(5)
            assert pipe.final() == (ScanState.CANCELLED, None)
            assert pipe.page(0).rows == tuple(hits[:3])
        finally:
            pipe.cancel()
            thread.join(5)


def test_stop_with_a_full_queue_keeps_queued_hits():
    for _ in range(30):
        pipe = ResultPipe(RetentionBudget(100, 100_000, 1))
        thread = start(pipe, [hit(j) for j in range(100)])
        deadline = monotonic() + 5
        while pipe.counters().queued != 1:
            assert monotonic() < deadline
            sleep(0.001)
        pipe.cancel()
        thread.join(5)
        assert not thread.is_alive()
        assert pipe.final() == (ScanState.CANCELLED, None)
        counters = pipe.counters()
        assert counters.admitted == counters.retained == 1


def test_oversized_hit_is_refused_before_waiting():
    pipe = ResultPipe(RetentionBudget(3, 255, 1))
    with pytest.raises(ValueError):
        pipe.put(hit(0, 100))
    assert pipe.counters().admitted == 0


def test_cancel_after_completion_does_not_change_the_outcome():
    pipe = ResultPipe()
    produce(pipe, [])
    pipe.cancel()
    assert pipe.final() == (ScanState.COMPLETED, None)
    assert not pipe.stop_requested


def test_stop_before_finish_turns_completion_into_cancellation():
    pipe = ResultPipe()
    pipe.cancel()
    assert pipe.finish(ScanState.COMPLETED) is ScanState.CANCELLED
    with pytest.raises(RuntimeError):
        pipe.finish(ScanState.COMPLETED)


def test_guard_rejection_frees_the_reservation():
    pipe = ResultPipe(RetentionBudget(10, 10_000, 4))
    assert pipe.put(hit(0)) is Admission.ADMITTED
    assert pipe.put(hit(1), lambda: False) is Admission.REJECTED
    pipe.finish(ScanState.FAILED)
    assert pipe.final() is not None
    counters = pipe.counters()
    assert counters.admitted == counters.retained == 1


def test_pages_are_bounded_and_carry_the_retention_epoch():
    pipe = ResultPipe(RetentionBudget(queue_size=450))  # producer and consumer in one thread
    produce(pipe, [hit(j) for j in range(450)])
    assert pipe.drain(1000) == 450
    assert pipe.final() == (ScanState.COMPLETED, None)
    assert [len(pipe.page(n).rows) for n in range(4)] == [200, 200, 50, 0]
    with pytest.raises(ValueError):
        pipe.page(0, 201)
    with pytest.raises(ValueError):
        pipe.page(-1)
    assert pipe.page(1).retention_epoch == 0 and pipe.page(1).rows[0].offset == 200


def test_stress_bounded_memory_with_lot_releases():
    pipe = ResultPipe(RetentionBudget(1000, 1 << 20, 64))
    n = 20_000
    thread = start(pipe, (Hit(i, i, i, i.to_bytes(8, "little") * 8) for i in range(n)))
    seen, deadline = 0, monotonic() + 60
    try:
        while True:
            pipe.drain(256)
            if pipe.final() is not None:
                break
            if pipe.limit_reached:
                rows = pipe.page(0).rows
                assert all(h.offset == seen + j for j, h in enumerate(rows))
                if pipe.discard_lot(pipe.retention_epoch, confirmed=True):
                    seen = pipe.counters().discarded
            assert monotonic() < deadline
            sleep(0.0005)
        assert pipe.counters().admitted == n
        assert pipe.peak_items <= 1000 and pipe.peak_bytes <= 1 << 20
    finally:
        pipe.cancel()
        thread.join(5)
