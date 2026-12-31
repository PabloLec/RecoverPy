"""Bounded polling for thread tests (deadlines detect hangs, not latency)."""

from time import monotonic, sleep


def wait_until(predicate, timeout=10.0, interval=0.002):
    deadline = monotonic() + timeout
    while not predicate():
        if monotonic() > deadline:
            raise AssertionError("condition not reached before the test deadline")
        sleep(interval)
