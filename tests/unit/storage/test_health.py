from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.health import (
    BYTES_THRESHOLD,
    PERIOD_NS,
    HealthMonitor,
    evaluate,
)
from recoverpy.lib.storage.models import HealthState, Observation

BASE = Observation(identity=(1, 2), version=(100, 5))


class Clock:
    def __init__(self) -> None:
        self.now = 0

    def __call__(self) -> int:
        return self.now


def test_evaluate_distinguishes_change_removal_and_lost_proof():
    assert evaluate(BASE, lambda: BASE) is HealthState.VALID
    assert evaluate(BASE, lambda: Observation((1, 3), (100, 5))) is HealthState.SOURCE_CHANGED
    assert evaluate(BASE, lambda: Observation((1, 2), (101, 5))) is HealthState.SOURCE_CHANGED

    def removed():
        raise StorageError(ErrorKind.NO_MEDIA, Stage.IDENTITY)

    def denied():
        raise StorageError(ErrorKind.ACCESS_DENIED, Stage.IDENTITY)

    assert evaluate(BASE, removed) is HealthState.SOURCE_REMOVED
    assert evaluate(BASE, denied) is HealthState.PROOF_LOST


def test_periodic_checks_follow_time_and_byte_cadence():
    clock, calls = Clock(), []

    def observe():
        calls.append(clock.now)
        return BASE

    monitor = HealthMonitor(BASE, observe, clock=clock)
    clock.now = PERIOD_NS - 1
    assert monitor.account(10) is False
    clock.now = PERIOD_NS
    assert monitor.account(10) is True
    monitor.check()
    assert calls == [PERIOD_NS]

    # 64 MiB read: due once at least one second elapsed since the last check.
    clock.now += 999_999_999
    assert monitor.account(BYTES_THRESHOLD) is False
    clock.now += 1
    assert monitor.account(0) is True


def test_invalidation_is_sticky_and_bumps_epoch_once():
    current = [BASE]
    monitor = HealthMonitor(BASE, lambda: current[0], clock=Clock())
    assert monitor.check() is HealthState.VALID and monitor.epoch == 0
    current[0] = Observation((1, 2), (999, 5))
    assert monitor.check() is HealthState.SOURCE_CHANGED and monitor.epoch == 1
    current[0] = BASE  # the same file coming back never revalidates
    assert monitor.check() is HealthState.SOURCE_CHANGED and monitor.epoch == 1
    monitor.invalidate(HealthState.SOURCE_REMOVED)
    assert monitor.state is HealthState.SOURCE_CHANGED and monitor.epoch == 1


def test_an_os_error_while_observing_loses_the_proof():
    def broken():
        raise OSError(5, "I/O error")

    assert evaluate(BASE, broken) is HealthState.PROOF_LOST


def test_an_invalidated_source_is_never_observed_again():
    calls = []
    current = [Observation((1, 2), (999, 5))]

    def observe():
        calls.append(1)
        return current[0]

    monitor = HealthMonitor(BASE, observe, clock=Clock())
    assert monitor.check() is HealthState.SOURCE_CHANGED and len(calls) == 1
    current[0] = BASE
    assert monitor.check() is HealthState.SOURCE_CHANGED
    assert len(calls) == 1  # no native I/O on a source already invalidated
