import pytest

from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.geometry import MAX_NATIVE_TRANSFER, View
from recoverpy.lib.storage.reader import read_view

DATA = bytes(range(256)) * 64  # 16 KiB


def _read(transport, offset, length, *, raw=False, exact=False, view=None, checkpoint=lambda: None):
    view = view or View(len(DATA), 0, len(DATA), 512 if raw else 1)
    return read_view(view, transport, offset, length, exact=exact, raw=raw, checkpoint=checkpoint)


def test_regular_short_positive_transfers_resume_at_exact_position():
    calls = []

    def dribble(position, n):
        calls.append((position, n))
        return DATA[position : position + min(n, 7)]

    assert _read(dribble, 100, 50) == DATA[100:150]
    assert calls[1] == (107, 43)


def test_zero_bytes_inside_the_source_is_a_short_read_not_eof():
    calls = []

    def empty(position, n):
        calls.append(position)
        if len(calls) > 3:
            raise AssertionError("the reader kept asking after an empty transfer")
        return b""

    with pytest.raises(StorageError) as info:
        _read(empty, 0, 10)
    assert info.value.kind is ErrorKind.SHORT_READ and calls == [0]


def test_raw_short_transfer_fails_without_partial_result():
    with pytest.raises(StorageError) as info:
        _read(lambda position, n: DATA[position : position + n - 1], 0, 512, raw=True)
    assert info.value.kind is ErrorKind.READ_ERROR


@pytest.mark.parametrize("bad", [None, bytearray(b"x"), "x", b"x" * 20])
def test_invalid_transfer_results_are_rejected(bad):
    with pytest.raises(StorageError):
        _read(lambda position, n: bad, 0, 10)


def test_failure_after_first_segment_returns_nothing():
    big = View(3 * MAX_NATIVE_TRANSFER, 0, 3 * MAX_NATIVE_TRANSFER)
    calls = []

    def flaky(position, n):
        calls.append(position)
        if len(calls) == 2:
            raise StorageError(ErrorKind.READ_ERROR, Stage.READ)
        return bytes(n)

    with pytest.raises(StorageError):
        _read(flaky, 0, 2 * MAX_NATIVE_TRANSFER, view=big)
    assert len(calls) == 2


def test_checkpoint_runs_before_io_and_can_cancel():
    calls = []

    class Stop(Exception):
        pass

    def checkpoint():
        raise Stop

    with pytest.raises(Stop):
        _read(lambda position, n: calls.append(position) or DATA[:n], 0, 10, checkpoint=checkpoint)
    assert calls == []


def test_exact_range_errors_happen_before_any_io():
    calls = []
    with pytest.raises(StorageError) as info:
        _read(lambda position, n: calls.append(position) or b"", len(DATA) - 1, 2, exact=True)
    assert info.value.kind is ErrorKind.OUT_OF_RANGE
    assert calls == []


def test_raw_short_transfer_is_never_stitched_even_if_the_rest_would_succeed():
    # n-1 bytes first, then valid answers: stitching would succeed, so only
    # the primary error and a single transport call prove it never happens.
    calls = []

    def short_then_valid(position, n):
        calls.append((position, n))
        size = n - 1 if len(calls) == 1 else n
        return DATA[position : position + size]

    with pytest.raises(StorageError) as info:
        _read(short_then_valid, 0, 512, raw=True)
    # A block device returns a short count when a later sector failed.
    assert info.value.kind is ErrorKind.READ_ERROR
    assert (info.value.offset, info.value.length) == (511, 1)
    assert calls == [(0, 512)]


def test_zero_bytes_after_a_partial_transfer_fails_instead_of_looping():
    calls = []

    def partial_then_nothing(position, n):
        calls.append(position)
        if len(calls) > 3:
            raise AssertionError("the reader kept asking after an empty transfer")
        return DATA[position : position + 4] if len(calls) == 1 else b""

    with pytest.raises(StorageError) as info:
        _read(partial_then_nothing, 0, 10)
    assert info.value.kind is ErrorKind.SHORT_READ and calls == [0, 4]


def test_an_aligned_view_is_never_read_with_the_ordinary_file_strategy():
    # Raw semantics (alignment, no stitching) cannot be dropped by a caller
    # that forgets the raw flag: the read is refused before any I/O.
    calls = []
    view = View(len(DATA), 0, len(DATA), 512)
    with pytest.raises(StorageError) as info:
        read_view(view, lambda p, n: calls.append(p) or DATA[p : p + n], 0, 512,
                  exact=True, raw=False, checkpoint=lambda: None)
    assert info.value.kind is ErrorKind.INVALID_GEOMETRY and calls == []


def test_a_read_across_native_transfers_returns_the_exact_bytes():
    size = 3 * MAX_NATIVE_TRANSFER
    big = View(size, 0, size)
    calls = []

    def pattern(position, n):
        calls.append((position, n))
        return bytes((position + i) * 7 % 251 for i in range(n))

    offset, length = MAX_NATIVE_TRANSFER - 5, MAX_NATIVE_TRANSFER + 10
    data = _read(pattern, offset, length, view=big)
    assert data == bytes((offset + i) * 7 % 251 for i in range(length))
    assert calls == [(offset, MAX_NATIVE_TRANSFER), (offset + MAX_NATIVE_TRANSFER, 10)]
