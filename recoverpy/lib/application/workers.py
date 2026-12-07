"""Owned worker threads of the application layer (reference §26.2, §26.5).

Every thread is non-daemon and owned by the controller, which joins it off
the UI thread before closing the source. No method here blocks the caller
except the explicit `join`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from threading import Condition, Event, Thread
from typing import Generic, TypeVar

from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError

T = TypeVar("T")
R = TypeVar("R")


def _as_storage_error(error: Exception, stage: Stage) -> StorageError:
    if isinstance(error, StorageError):
        return error
    return StorageError(ErrorKind.NATIVE_ERROR, stage, detail=type(error).__name__)


class HandoffState(Enum):
    OPENING = "opening"
    READY = "ready"
    CLAIMED = "claimed"
    ABANDONED = "abandoned"
    FAILED = "failed"


class OpenHandoff(Generic[R]):
    """One outstanding open; the opened resource has exactly one closer.

    Until `claim`, the worker owns a successful result. `abandon` before the
    claim makes the worker close it itself (off the UI thread). Ownership is
    never transferred through a UI message.
    """

    def __init__(
        self,
        open_: Callable[[], R],
        close: Callable[[R], None],
        *,
        name: str = "recoverpy-open",
        thread_factory: Callable[..., Thread] = Thread,
    ) -> None:
        self._open = open_
        self._close = close
        self._cv = Condition()
        self._state = HandoffState.OPENING
        self._ready: R | None = None
        self.error: StorageError | None = None
        self.close_error: StorageError | None = None
        self._thread_factory = thread_factory
        self._stale_closer: Thread | None = None
        self._thread = thread_factory(target=self._run, name=name, daemon=False)
        self._thread.start()

    @property
    def state(self) -> HandoffState:
        with self._cv:
            return self._state

    def claim(self) -> R | None:
        with self._cv:
            if self._state is not HandoffState.READY:
                return None
            value, self._ready = self._ready, None
            self._state = HandoffState.CLAIMED
            return value

    def abandon(self) -> bool:
        """False only if the resource was already claimed."""
        with self._cv:
            if self._state is HandoffState.CLAIMED:
                return False
            if self._state in (HandoffState.OPENING, HandoffState.READY):
                stale = self._ready if self._state is HandoffState.READY else None
                self._ready = None
                self._state = HandoffState.ABANDONED
            else:
                return True
        if stale is not None:
            # Close on a dedicated owner thread, never on the caller (UI).
            closer = self._thread_factory(
                target=self._close_stale, args=(stale,), name="recoverpy-open-close", daemon=False
            )
            with self._cv:
                self._stale_closer = closer
            closer.start()
        return True

    def _close_stale(self, value: R) -> None:
        try:
            self._close(value)
        except Exception as error:  # noqa: BLE001 - worker boundary, typed below
            self.close_error = _as_storage_error(error, Stage.CLOSE)

    def _threads(self) -> tuple[Thread, ...]:
        with self._cv:
            closer = self._stale_closer
        return (self._thread,) if closer is None else (self._thread, closer)

    @property
    def alive(self) -> bool:
        return any(thread.is_alive() for thread in self._threads())

    def join(self, timeout: float | None = None) -> bool:
        """Wait for the open (and a stale close) to really return; off the UI."""
        self._thread.join(timeout)
        for thread in self._threads()[1:]:
            thread.join(timeout)
        return not self.alive

    def _run(self) -> None:
        try:
            value = self._open()
        except Exception as error:  # noqa: BLE001 - worker boundary, typed below
            with self._cv:
                self.error = _as_storage_error(error, Stage.OPEN)
                if self._state is HandoffState.OPENING:
                    self._state = HandoffState.FAILED
            return
        with self._cv:
            if self._state is HandoffState.OPENING:
                self._ready = value
                self._state = HandoffState.READY
                return
        # Abandoned while opening: this worker still owns the resource.
        self._close_stale(value)


@dataclass(frozen=True, slots=True)
class Reply(Generic[T]):
    ticket: int
    value: T | None = None
    error: StorageError | None = None


class LatestWorker(Generic[T, R]):
    """One worker, one active job, one replaceable pending request and one
    replaceable result. Results must be immutable values, never resources.

    Session health is published by the operation itself (on the session),
    independently of this freshness-filtered reply.
    """

    def __init__(
        self,
        operation: Callable[[T, Event], R],
        *,
        name: str,
        thread_factory: Callable[..., Thread] = Thread,
    ) -> None:
        self._operation = operation
        self._cv = Condition()
        self._ticket = 0
        self._pending: tuple[int, T] | None = None
        self._result: Reply[R] | None = None
        self._running: int | None = None
        self._closed = False
        self._stop = Event()
        self._thread = thread_factory(target=self._run, name=name, daemon=False)
        self._thread.start()

    def submit(self, value: T) -> int | None:
        with self._cv:
            if self._closed:
                return None
            self._ticket += 1
            self._pending = (self._ticket, value)
            self._result = None
            self._cv.notify_all()
            return self._ticket

    def invalidate(self) -> None:
        """Forget the pending request and any unread result."""
        with self._cv:
            self._ticket += 1
            self._pending = self._result = None

    def poll(self) -> Reply[R] | None:
        with self._cv:
            result, self._result = self._result, None
            return result

    @property
    def busy(self) -> bool:
        with self._cv:
            return self._running is not None or self._pending is not None

    def request_stop(self) -> None:
        with self._cv:
            self._closed = True
            self._stop.set()
            self._ticket += 1
            self._pending = self._result = None
            self._cv.notify_all()

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> bool:
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._closed or self._pending is not None)
                if self._closed or self._pending is None:
                    return
                ticket, value = self._pending
                self._pending = None
                self._running = ticket
            try:
                reply: Reply[R] = Reply(ticket, self._operation(value, self._stop))
            except Exception as error:  # noqa: BLE001 - worker boundary, typed below
                reply = Reply(ticket, error=_as_storage_error(error, Stage.READ))
            finally:
                with self._cv:
                    self._running = None
            with self._cv:
                if not self._closed and ticket == self._ticket:
                    self._result = reply
