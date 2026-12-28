"""Opened source session: the single owner of a native transport.

- One transport per session, never reopened or duplicated. Scan, preview
  and direct export reads all go through the same session and are
  serialized by a lease, so seek+read pairs never interleave.
- Native calls run outside the internal lock; the lock only guards state.
- `request_close` is non-blocking and idempotent; `finish_close` runs once,
  off the UI thread, after every in-flight read has really returned.
- A failed read asks whether the source is still there: a disk that was
  unplugged answers with the same error as a bad sector, or with no data.
- After an invalidation (media changed, removed, proof lost) no new I/O is
  started; the invalidation is terminal for the session.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Generator
from contextlib import contextmanager
from threading import Condition
from time import monotonic_ns, sleep

from recoverpy.lib.storage.contracts import Checkpoint, NativeTransport, no_checkpoint
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError, from_os_error
from recoverpy.lib.storage.health import HealthMonitor, evaluate
from recoverpy.lib.storage.models import HealthState, OpenedInfo
from recoverpy.lib.storage.reader import read_view

_HEALTH_ERRORS = {
    HealthState.SOURCE_CHANGED: ErrorKind.SOURCE_CHANGED,
    HealthState.SOURCE_REMOVED: ErrorKind.SOURCE_REMOVED,
    HealthState.PROOF_LOST: ErrorKind.PROOF_LOST,
}

# The system takes a moment to withdraw a disk whose reads already fail.
REMOVAL_SECONDS = 0.5
_MAY_BE_REMOVED = frozenset({ErrorKind.READ_ERROR, ErrorKind.SHORT_READ})

ROLE_SCAN = "scan"
ROLE_PREVIEW = "preview"

_INVALIDATION_STATES = {
    ErrorKind.NO_MEDIA: HealthState.SOURCE_REMOVED,
    ErrorKind.DEVICE_CHANGED: HealthState.SOURCE_REMOVED,
    ErrorKind.SOURCE_REMOVED: HealthState.SOURCE_REMOVED,
    ErrorKind.SOURCE_CHANGED: HealthState.SOURCE_CHANGED,
    ErrorKind.PROOF_LOST: HealthState.PROOF_LOST,
}


class OpenedSource:
    """Reader over one opened source; implements `contracts.Reader`."""

    def __init__(
        self,
        info: OpenedInfo,
        transport: NativeTransport,
        *,
        clock: Callable[[], int] = monotonic_ns,
        wait: Callable[[float], None] = sleep,
    ) -> None:
        self._info = info
        self._wait = wait
        self._read_failed = False
        self._transport = transport
        self._health = HealthMonitor(info.baseline, transport.observe, clock=clock)
        self._cv = Condition()
        self._busy = False
        self._waiting: Counter[str] = Counter()
        self._last_role: str | None = None
        self._closing = False
        self._close_started = False
        self._closed = False
        self.close_error: StorageError | None = None

    # ------------------------------------------------------------------ state
    @property
    def info(self) -> OpenedInfo:
        return self._info

    @property
    def health(self) -> HealthState:
        with self._cv:
            return self._health.state

    @property
    def epoch(self) -> int:
        with self._cv:
            return self._health.epoch

    @property
    def closing(self) -> bool:
        with self._cv:
            return self._closing

    @property
    def closed(self) -> bool:
        with self._cv:
            return self._closed

    # ------------------------------------------------------------------ lease
    def _raise_if_unusable(self) -> None:
        if self._closing:
            raise StorageError(ErrorKind.SESSION_CLOSED, Stage.READ)
        state = self._health.state
        if state is not HealthState.VALID:
            raise StorageError(_HEALTH_ERRORS[state], Stage.IDENTITY)

    def _may_enter(self, role: str) -> bool:
        if self._closing:
            return True
        if self._busy:
            return False
        # Alternate when another role is also waiting: a scan chaining
        # windows cannot starve a preview, and vice versa.
        contenders = sum(1 for count in self._waiting.values() if count)
        return contenders <= 1 or self._last_role != role

    @contextmanager
    def lease(self, role: str = ROLE_SCAN) -> Generator[None]:
        """Exclusive use of the transport for one operation (worker threads only).

        Never held across a pause, a result admission or a UI callback.
        """
        with self._cv:
            self._waiting[role] += 1
            try:
                self._cv.wait_for(lambda: self._may_enter(role))
                self._raise_if_unusable()
                self._busy = True
            finally:
                self._waiting[role] -= 1
                self._cv.notify_all()
        try:
            yield
        finally:
            with self._cv:
                self._busy = False
                self._last_role = role
                self._cv.notify_all()

    # ------------------------------------------------------------------ reads
    def read_at(
        self,
        offset: int,
        length: int,
        checkpoint: Checkpoint = no_checkpoint,
        *,
        role: str = ROLE_SCAN,
    ) -> bytes:
        return self._read(offset, length, exact=False, checkpoint=checkpoint, role=role)

    def read_exact(
        self,
        offset: int,
        length: int,
        checkpoint: Checkpoint = no_checkpoint,
        *,
        role: str = ROLE_SCAN,
    ) -> bytes:
        return self._read(offset, length, exact=True, checkpoint=checkpoint, role=role)

    def _read(
        self, offset: int, length: int, *, exact: bool, checkpoint: Checkpoint, role: str
    ) -> bytes:
        with self.lease(role):
            try:
                data = read_view(
                    self._info.view,
                    self._transport.read_native,
                    offset,
                    length,
                    exact=exact,
                    raw=self._info.raw,
                    checkpoint=checkpoint,
                )
            except StorageError as error:
                raise self._explained(error) from None
            except OSError as error:
                converted = from_os_error(error, Stage.READ, offset=offset, length=length)
                raise self._explained(converted) from None
            # A periodic check that fails withholds the bytes just read.
            with self._cv:
                due = self._health.account(len(data))
            state = self._observe_and_record() if due else self.health
            if state is not HealthState.VALID:
                raise StorageError(_HEALTH_ERRORS[state], Stage.IDENTITY, offset=offset)
            return data

    def check_health(self, *, role: str = ROLE_SCAN) -> HealthState:
        """Forced health check at a workflow frontier (under the lease)."""
        try:
            with self.lease(role):
                return self._observe_and_record()
        except StorageError:
            return self.health

    def _observe_and_record(self) -> HealthState:
        """Native observation under the lease, never under the state lock."""
        with self._cv:
            current = self._health.state
        if current is HealthState.VALID:
            current = evaluate(self._info.baseline, self._transport.observe)
        with self._cv:
            return self._health.record(current)

    def _explained(self, error: StorageError) -> StorageError:
        """The failure of a read, or the removal of the source behind it."""
        self._invalidate_for(error)
        if error.kind not in _MAY_BE_REMOVED:
            return error
        state = self._observe_and_record()
        if state is HealthState.VALID and not self._read_failed:
            # Once: a failing disk may give thousands of errors.
            self._wait(REMOVAL_SECONDS)
            state = self._observe_and_record()
        self._read_failed = True
        if state is HealthState.VALID:
            return error
        return StorageError(
            _HEALTH_ERRORS[state], Stage.IDENTITY, offset=error.offset, length=error.length
        )

    def _invalidate_for(self, error: StorageError) -> None:
        state = _INVALIDATION_STATES.get(error.kind)
        if state is not None:
            with self._cv:
                self._health.invalidate(state)

    # ------------------------------------------------------------------ close
    def request_close(self) -> None:
        """Refuse new leases; never blocks and never closes in-flight I/O."""
        with self._cv:
            self._closing = True
            self._cv.notify_all()

    def finish_close(self) -> None:
        """Close the transport exactly once, after in-flight reads returned.

        Must run on a worker (it may wait for a slow native read).
        """
        with self._cv:
            if self._close_started:
                raise RuntimeError("finish_close called twice")
            self._closing = True
            self._close_started = True
            self._cv.wait_for(lambda: not self._busy)
        try:
            self._transport.close()
        except StorageError as error:
            self.close_error = error
        except OSError as error:
            self.close_error = StorageError(
                ErrorKind.CLOSE_ERROR, Stage.CLOSE, detail=type(error).__name__
            )
        finally:
            with self._cv:
                self._closed = True
                self._cv.notify_all()
