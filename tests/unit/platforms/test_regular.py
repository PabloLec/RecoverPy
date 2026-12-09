"""Output-file helpers shared by every destination (regular.py)."""

import errno
import os

import pytest

from recoverpy.lib.platforms.regular import (
    WRITE_CHUNK,
    fill_created,
    is_collision,
    not_created,
    write_all,
)
from recoverpy.lib.storage.errors import ErrorKind


class Sink:
    """A write() that accepts at most `step` bytes per call."""

    def __init__(self, step: int) -> None:
        self.step = step
        self.data = bytearray()
        self.requests: list[int] = []

    def __call__(self, fd: int, view: memoryview) -> int:
        self.requests.append(len(view))
        count = min(self.step, len(view))
        self.data += view[:count]
        return count


def test_short_writes_resume_where_they_stopped():
    sink = Sink(step=3)
    data = bytes(range(10))
    assert write_all(0, data, lambda: False, sink) == (10, None)
    assert bytes(sink.data) == data
    assert sink.requests == [10, 7, 4, 1]


def test_large_data_is_written_in_bounded_chunks():
    sink = Sink(step=WRITE_CHUNK)
    data = os.urandom(2 * WRITE_CHUNK + 5)
    assert write_all(0, data, lambda: False, sink) == (len(data), None)
    assert bytes(sink.data) == data
    assert sink.requests == [WRITE_CHUNK, WRITE_CHUNK, 5]


@pytest.mark.parametrize("count", [0, 5, -1, None, True])
def test_an_impossible_write_count_stops_the_save(count):
    written, error = write_all(0, b"abcd", lambda: False, lambda fd, view: count)
    assert written == 0 and error is not None and error.kind is ErrorKind.OUTPUT_ERROR


def test_cancellation_between_chunks_reports_what_was_written():
    calls = []
    sink = Sink(step=2)
    written, error = write_all(0, b"abcdef", lambda: len(calls.append(1) or calls) > 2, sink)
    assert written == 4 and bytes(sink.data) == b"abcd"
    assert error is not None and error.kind is ErrorKind.CANCELLED


@pytest.mark.parametrize("winerror", [80, 183])  # ERROR_FILE_EXISTS, ERROR_ALREADY_EXISTS
def test_windows_codes_for_an_existing_file_are_collisions(winerror):
    failure = OSError(errno.EINVAL, "exists")
    failure.winerror = winerror  # set by Windows on its OSError
    assert is_collision(failure)
    assert not_created(failure).collision


@pytest.mark.parametrize("winerror", [None, 5, 81, 184])
def test_other_errors_are_not_collisions(winerror):
    failure = OSError(errno.EACCES, "denied")
    if winerror is not None:
        failure.winerror = winerror
    assert not is_collision(failure)
    report = not_created(failure)
    assert not report.collision and not report.created and report.error is not None
    assert is_collision(OSError(errno.EEXIST, "exists"))


def test_a_created_output_that_is_not_a_regular_file_gets_no_byte():
    read_end, write_end = os.pipe()
    closed = []
    try:
        filled = fill_created(
            write_end, b"data", lambda: False,
            may_write=lambda: None,
            write=lambda fd, view: pytest.fail("wrote into a pipe"),
            sync=lambda fd: None,
            close=lambda fd: closed.append(fd),
        )
    finally:
        os.close(read_end)
        os.close(write_end)
    assert filled.written == 0 and filled.error is not None
    assert filled.error.kind is ErrorKind.OUTPUT_ERROR and closed == [write_end]
