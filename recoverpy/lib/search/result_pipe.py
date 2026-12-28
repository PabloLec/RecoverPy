"""Bounded result admission between one scan producer and one UI consumer (§20.5).

- Both budgets apply together (items AND accounting bytes), counted over
  every reservation: in transit, queued and retained.
- A candidate is reserved, then queued with `put_nowait` under the same
  Condition: admission and counters are atomic. No blocking put, I/O, UI
  call or long computation happens under the lock.
- When the budget is full the producer waits (PAUSED_LIMIT). Only an explicit,
  confirmed `discard_lot` frees capacity; nothing is dropped silently.
- `finish` is the single linearization point between a stop request and the
  end of production. The consumer reports a terminal outcome only once the
  producer is done and the queue is drained.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import Enum
from queue import Empty, Full, Queue
from threading import Condition

from recoverpy.lib.search.models import (
    MAX_PAGE_SIZE,
    MAX_PREVIEW_BYTES,
    RESULTS_PER_POLL,
    Hit,
    ResultCounters,
    ResultPage,
    RetentionBudget,
    ScanState,
)
from recoverpy.lib.storage.errors import StorageError


class Admission(Enum):
    ADMITTED = "admitted"
    STOPPED = "stopped"
    REJECTED = "rejected"  # the admission guard refused (source invalidated)


class ResultPipe:
    def __init__(self, budget: RetentionBudget | None = None) -> None:
        self.budget = budget or RetentionBudget()
        self._queue: Queue[Hit] = Queue(maxsize=self.budget.queue_size)
        self._cv = Condition()
        self._reserved_items = 0
        self._reserved_bytes = 0
        self._stop = False
        self._limit = False
        self._done = False
        self._outcome: ScanState | None = None
        self._error: StorageError | None = None
        self._admitted = 0
        self._discarded = 0
        self._epoch = 0
        self.peak_items = 0
        self.peak_bytes = 0
        # Consumer-owned store (UI thread); only `discard_lot` mutates it under
        # the lock as well, so counters stay consistent.
        self._rows: list[Hit] = []
        self._retained_bytes = 0

    # ------------------------------------------------------------ producer side
    def put(self, hit: Hit, guard: Callable[[], bool] = lambda: True) -> Admission:
        """Reserve then queue `hit`; waits (without any source lease) while the
        budget or the queue is full. `guard` runs under the lock right before
        admission and must be a short, non-blocking check."""
        if len(hit.preview) > MAX_PREVIEW_BYTES or hit.cost > self.budget.max_bytes:
            raise ValueError("hit exceeds the retention budget")
        with self._cv:
            if not self._reserve(hit):
                return Admission.STOPPED
            admitted = False
            try:
                while not self._stop:
                    if not guard():
                        return Admission.REJECTED
                    try:
                        self._queue.put_nowait(hit)
                    except Full:
                        self._cv.wait()
                        continue
                    admitted = True
                    self._admitted += 1
                    return Admission.ADMITTED
                return Admission.STOPPED
            finally:
                if not admitted:
                    self._reserved_items -= 1
                    self._reserved_bytes -= hit.cost
                    self._cv.notify_all()

    def _reserve(self, hit: Hit) -> bool:
        budget = self.budget
        try:
            while not self._stop:
                if (
                    self._reserved_items < budget.max_items
                    and self._reserved_bytes + hit.cost <= budget.max_bytes
                ):
                    self._reserved_items += 1
                    self._reserved_bytes += hit.cost
                    self.peak_items = max(self.peak_items, self._reserved_items)
                    self.peak_bytes = max(self.peak_bytes, self._reserved_bytes)
                    return True
                self._limit = True
                self._cv.wait()
            return False
        finally:
            self._limit = False

    def finish(self, outcome: ScanState, error: StorageError | None = None) -> ScanState:
        """Publish the producer outcome once; a stop wins over a clean end,
        a real failure wins over a stop."""
        if not outcome.terminal:
            raise ValueError("terminal outcome expected")
        with self._cv:
            if self._done:
                raise RuntimeError("finish called twice")
            if outcome in (ScanState.COMPLETED, ScanState.COMPLETED_WITH_GAPS) and self._stop:
                outcome = ScanState.CANCELLED
            self._outcome = outcome
            self._error = error
            self._done = True
            self._cv.notify_all()
            return outcome

    # ----------------------------------------------------------- shared control
    def cancel(self) -> None:
        """Stop production; already admitted results stay drainable."""
        with self._cv:
            if not self._done:
                self._stop = True
            self._cv.notify_all()

    @property
    def stop_requested(self) -> bool:
        with self._cv:
            return self._stop

    @property
    def limit_reached(self) -> bool:
        with self._cv:
            return self._limit

    @property
    def done(self) -> bool:
        with self._cv:
            return self._done

    # ------------------------------------------------------------ consumer side
    def drain(self, batch: int = RESULTS_PER_POLL) -> int:
        """Move at most `batch` queued hits to the store (never blocks)."""
        moved = 0
        with self._cv:
            for _ in range(batch):
                try:
                    hit = self._queue.get_nowait()
                except Empty:
                    break
                self._rows.append(hit)
                self._retained_bytes += hit.cost
                moved += 1
            if moved:
                self._cv.notify_all()
        return moved

    def final(self) -> tuple[ScanState, StorageError | None] | None:
        """Terminal outcome once the producer is done and the queue is empty."""
        with self._cv:
            if not self._done:
                return None
        self.drain()
        with self._cv:
            if not self._queue.empty():
                return None
            assert self._discarded + len(self._rows) == self._admitted
            assert self._reserved_items == len(self._rows)
            assert self._outcome is not None
            return self._outcome, self._error

    def discard_lot(self, expected_epoch: int, *, confirmed: bool) -> bool:
        """Release the retained lot to let a limited scan continue.

        Only valid while the producer waits on the limit with nothing queued
        or in transit; stale (double click) requests have no effect.
        """
        with self._cv:
            if not confirmed or expected_epoch != self._epoch:
                return False
            if not self._limit or not self._rows:
                return False
            count, size = len(self._rows), self._retained_bytes
            if self._reserved_items != count or self._reserved_bytes != size:
                return False
            self._rows.clear()
            self._retained_bytes = 0
            self._discarded += count
            self._epoch += 1
            self._reserved_items -= count
            self._reserved_bytes -= size
            self._cv.notify_all()
            return True

    def counters(self) -> ResultCounters:
        with self._cv:
            counters = ResultCounters(
                self._admitted, self._discarded, len(self._rows), self._queue.qsize()
            )
        assert counters.admitted == counters.discarded + counters.retained + counters.queued
        return counters

    @property
    def retention_epoch(self) -> int:
        with self._cv:
            return self._epoch

    def page(self, number: int, page_size: int = MAX_PAGE_SIZE) -> ResultPage:
        if type(number) is not int or number < 0:
            raise ValueError("page number")
        if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError("page size")
        start = number * page_size
        with self._cv:
            return ResultPage(self._epoch, number, tuple(self._rows[start : start + page_size]))

    def since(self, epoch: int, start: int, limit: int) -> tuple[int, tuple[Hit, ...]]:
        """The current epoch and, if it is `epoch`, the results kept from `start`."""
        with self._cv:
            rows = self._rows[start : start + limit] if epoch == self._epoch else ()
            return self._epoch, tuple(rows)

    def retained(self, index: int) -> Hit | None:
        with self._cv:
            return self._rows[index] if 0 <= index < len(self._rows) else None
