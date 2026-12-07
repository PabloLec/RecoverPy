"""Media health: baseline evidence, invalidation epoch and check cadence (§30).

The baseline is frozen when the session opens. Every later observation of
the same handle is compared to it; any difference, removal or loss of proof
invalidates the session for good (a refresh never makes it valid again).
This detects *known* changes only: a same-size overwrite between two checks
can stay invisible, so the UI says "no change detected", never "unchanged".
"""

from __future__ import annotations

from collections.abc import Callable
from time import monotonic_ns

from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.storage.models import HealthState, Observation

PERIOD_NS = 2_000_000_000
BYTES_THRESHOLD = 64 << 20
BYTES_MIN_PERIOD_NS = 1_000_000_000

_REMOVAL_KINDS = frozenset(
    {
        ErrorKind.NOT_FOUND,
        ErrorKind.NO_MEDIA,
        ErrorKind.DEVICE_CHANGED,
        ErrorKind.SOURCE_REMOVED,
    }
)


def evaluate(baseline: Observation, observe: Callable[[], Observation]) -> HealthState:
    """Compare a fresh observation of the handle to the session baseline."""
    try:
        current = observe()
    except StorageError as error:
        return (
            HealthState.SOURCE_REMOVED
            if error.kind in _REMOVAL_KINDS
            else HealthState.PROOF_LOST
        )
    except OSError:
        return HealthState.PROOF_LOST
    if current.identity != baseline.identity or current.version != baseline.version:
        return HealthState.SOURCE_CHANGED
    return HealthState.VALID


class HealthMonitor:
    """State and cadence only; not thread-safe.

    The session runs native observations under its lease but outside its
    state lock, then records the result under that lock.
    """

    def __init__(
        self,
        baseline: Observation,
        observe: Callable[[], Observation],
        *,
        clock: Callable[[], int] = monotonic_ns,
    ) -> None:
        self._baseline = baseline
        self._observe = observe
        self._clock = clock
        self._state = HealthState.VALID
        self._epoch = 0
        self._last_check = clock()
        self._bytes_since_check = 0

    @property
    def state(self) -> HealthState:
        return self._state

    @property
    def epoch(self) -> int:
        """Incremented once, at the first known invalidation."""
        return self._epoch

    def invalidate(self, state: HealthState) -> None:
        if state is HealthState.VALID or self._state is not HealthState.VALID:
            return
        self._state = state
        self._epoch += 1

    def record(self, observed: HealthState) -> HealthState:
        """Apply the result of a native observation and restart the cadence."""
        self.invalidate(observed)
        self._last_check = self._clock()
        self._bytes_since_check = 0
        return self._state

    def check(self) -> HealthState:
        """Observe and record in one step (single-threaded callers only)."""
        if self._state is not HealthState.VALID:
            return self.record(self._state)
        return self.record(evaluate(self._baseline, self._observe))

    def account(self, nbytes: int) -> bool:
        """Count bytes actually returned; True when a periodic check is due."""
        self._bytes_since_check += nbytes
        elapsed = self._clock() - self._last_check
        return elapsed >= PERIOD_NS or (
            self._bytes_since_check >= BYTES_THRESHOLD and elapsed >= BYTES_MIN_PERIOD_NS
        )
