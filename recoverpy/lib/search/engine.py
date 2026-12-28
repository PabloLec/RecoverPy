"""One search run over an opened source (reference §16.4, §20.5, §24.3, §30.3).

A run owns one non-daemon producer thread: read a window under a short
lease, release it, match, then admit hits one at a time through the result
pipe. Pause, stop and the retention limit are checked between windows and
between candidates, never while a native read is in flight.

Terminal outcomes are immutable:
- COMPLETED: the whole source was covered without error, the forced health
  check at the end passed and no stop was requested;
- COMPLETED_WITH_GAPS: the same, for a run asked to skip unreadable ranges
  that met at least one (`RunSnapshot.unreadable` lists them);
- CANCELLED: a stop was requested and observed before any real fault;
- FAILED: a real fault, including a source invalidated during the run.

The run never closes the source. Methods other than `start`, `pause`,
`resume`, `stop` and `poll` must not be called from the UI thread.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterator
from threading import Condition, Thread

from recoverpy.lib.search.models import (
    RESULTS_PER_POLL,
    Hit,
    RetentionBudget,
    RunSnapshot,
    ScanSettings,
    ScanState,
)
from recoverpy.lib.search.query import SearchQuery
from recoverpy.lib.search.result_pipe import Admission, ResultPipe
from recoverpy.lib.search.scanner import scan_grouped
from recoverpy.lib.search.tolerant import (
    Coverage,
    IsolationLimits,
    read_unit,
    scan_tolerant,
)
from recoverpy.lib.storage.contracts import SourceSession
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.geometry import progress_percent
from recoverpy.lib.storage.models import HealthState

_HEALTH_KINDS = {
    HealthState.SOURCE_CHANGED: ErrorKind.SOURCE_CHANGED,
    HealthState.SOURCE_REMOVED: ErrorKind.SOURCE_REMOVED,
    HealthState.PROOF_LOST: ErrorKind.PROOF_LOST,
}


class ScanCancelled(Exception):
    """Raised at a checkpoint once a stop was requested."""


def _health_error(state: HealthState) -> StorageError:
    return StorageError(_HEALTH_KINDS[state], Stage.IDENTITY)


class ScanRun:
    def __init__(
        self,
        source: SourceSession,
        query: SearchQuery,
        *,
        run_id: int,
        settings: ScanSettings | None = None,
        budget: RetentionBudget | None = None,
        skip_unreadable: bool = False,
        isolation: IsolationLimits | None = None,
        give_way: Callable[[], None] = lambda: None,
        thread_factory: Callable[..., Thread] = Thread,
    ) -> None:
        if skip_unreadable and query.lines:
            raise ValueError("a multi-line query cannot skip unreadable ranges")
        self.run_id = run_id
        self.query = query
        self._source = source
        self._settings = settings or ScanSettings()
        self.pipe = ResultPipe(budget)
        self._cv = Condition()
        self._pause_requested = False
        self._paused = False
        self._stop = False
        self._frontier = 0
        self._started = False
        self._terminal: tuple[ScanState, StorageError | None] | None = None
        self._coverage = Coverage() if skip_unreadable else None
        self._isolation = isolation
        self._give_way = give_way
        self._thread = thread_factory(
            target=self._run, name=f"recoverpy-scan-{run_id}", daemon=False
        )

    # ------------------------------------------------------------- UI commands
    def start(self) -> None:
        with self._cv:
            if self._started:
                raise RuntimeError("run already started")
            self._started = True
        self._thread.start()

    def pause(self) -> None:
        with self._cv:
            if not self._stop:
                self._pause_requested = True

    def resume(self) -> None:
        with self._cv:
            self._pause_requested = False
            self._cv.notify_all()

    def stop(self) -> None:
        """Non-blocking: wakes a paused or limited producer, which ends at its
        next checkpoint. Admitted results stay available."""
        with self._cv:
            self._stop = True
            self._pause_requested = False
            self._cv.notify_all()
        self.pipe.cancel()

    @property
    def thread_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> bool:
        """Wait for the producer (never from the UI thread)."""
        if self._started:
            self._thread.join(timeout)
        return not self._thread.is_alive()

    def poll(self, batch: int = RESULTS_PER_POLL) -> RunSnapshot:
        """Drain a bounded batch and return a coherent snapshot (UI thread)."""
        if self._terminal is None:
            self.pipe.drain(batch)
            self._terminal = self.pipe.final()
        size = self._source.info.size
        with self._cv:
            frontier = self._frontier
            stop, pause_requested, paused = self._stop, self._pause_requested, self._paused
        error = None
        if self._terminal is not None:
            state, error = self._terminal
        elif stop:
            state = ScanState.CANCELLING
        elif self.pipe.limit_reached:
            state = ScanState.PAUSED_LIMIT
        elif pause_requested:
            state = ScanState.PAUSED if paused else ScanState.PAUSING
        else:
            state = ScanState.RUNNING
        return RunSnapshot(
            run_id=self.run_id,
            session_id=self._source.info.session_id,
            state=state,
            frontier=frontier,
            size=size,
            progress=progress_percent(
                frontier,
                size,
                completed=state in (ScanState.COMPLETED, ScanState.COMPLETED_WITH_GAPS),
            ),
            counters=self.pipe.counters(),
            retention_epoch=self.pipe.retention_epoch,
            error=error,
            unreadable=self._coverage.summary() if self._coverage is not None else None,
        )

    # --------------------------------------------------------------- producer
    def _cancel_check(self) -> None:
        """Non-blocking check used between native transfers (under a lease)."""
        if self._stop:
            raise ScanCancelled

    def _checkpoint(self) -> None:
        """Blocking pause point, never called while holding a lease."""
        self._give_way()
        with self._cv:
            if self._pause_requested and not self._stop:
                self._paused = True
                try:
                    self._cv.wait_for(lambda: self._stop or not self._pause_requested)
                finally:
                    self._paused = False
            if self._stop:
                raise ScanCancelled

    def _commit(self, frontier: int) -> None:
        with self._cv:
            if frontier < self._frontier:
                raise ValueError("frontier moved backwards")
            self._frontier = frontier

    def _read(self, offset: int, length: int) -> bytes:
        return self._source.read_exact(offset, length, self._cancel_check)

    def _confirm_read_error(self, error: StorageError) -> None:
        """A media read error may be skipped only while no stop was asked
        (the error is then the real outcome) and the source is still the
        one that was opened."""
        if self._stop:
            raise error
        state = self._source.check_health()
        if state is not HealthState.VALID:
            raise _health_error(state)

    def _scan(self, size: int) -> Generator[Hit]:
        info = self._source.info
        if self._coverage is None:
            return scan_grouped(
                self._read,
                size,
                self.query,
                info.display_block_size,
                self._settings,
                checkpoint=self._checkpoint,
                commit=self._commit,
            )
        return scan_tolerant(
            self._read,
            size,
            self.query,
            info.display_block_size,
            self._settings,
            unit=read_unit(info.view.alignment),
            coverage=self._coverage,
            confirm=self._confirm_read_error,
            checkpoint=self._checkpoint,
            commit=self._commit,
            limits=self._isolation,
        )

    def _admissible(self) -> bool:
        return self._source.health is HealthState.VALID

    def _admit_all(self, hits: Iterator[Hit]) -> bool:
        """Hand every hit to the result pipe; False if the run was stopped."""
        for hit in hits:
            admission = self.pipe.put(hit, self._admissible)
            if admission is Admission.STOPPED:
                return False
            if admission is Admission.REJECTED:
                raise _health_error(self._source.health)
        return True

    def _verify_complete(self, size: int) -> None:
        """A completed scan read a still valid source up to its end."""
        state = self._source.check_health()
        if state is not HealthState.VALID:
            raise _health_error(state)
        with self._cv:
            covered = self._frontier == size
        if not covered:
            raise StorageError(ErrorKind.NATIVE_ERROR, Stage.READ, detail="coverage")

    def _run(self) -> None:
        outcome = ScanState.COMPLETED
        error: StorageError | None = None
        hits = None
        try:
            if self._source.check_health() is not HealthState.VALID:
                raise _health_error(self._source.health)
            size = self._source.info.size
            hits = self._scan(size)
            if self._admit_all(hits):
                self._verify_complete(size)
                if self._coverage is not None and self._coverage.summary().gaps:
                    outcome = ScanState.COMPLETED_WITH_GAPS
            else:
                outcome = ScanState.CANCELLED
        except ScanCancelled:
            outcome = ScanState.CANCELLED if self._stop else ScanState.FAILED
        except StorageError as failure:
            if failure.kind is ErrorKind.CANCELLED and self._stop:
                outcome = ScanState.CANCELLED
            else:
                outcome, error = ScanState.FAILED, failure
        except Exception as failure:  # noqa: BLE001 - worker boundary, typed below
            outcome = ScanState.FAILED
            error = StorageError(
                ErrorKind.NATIVE_ERROR, Stage.READ, detail=type(failure).__name__
            )
        except BaseException:
            outcome = ScanState.FAILED
            raise
        finally:
            # Drop the suspended generator (and its window) on its owner thread.
            if hits is not None:
                try:
                    hits.close()
                except Exception:  # noqa: BLE001 - worker boundary, typed below
                    if error is None:
                        outcome = ScanState.FAILED
                        error = StorageError(
                            ErrorKind.NATIVE_ERROR, Stage.READ, detail="cleanup"
                        )
            self.pipe.finish(outcome, error)
