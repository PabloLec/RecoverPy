"""Scan through unreadable ranges against an independent oracle (reference §24.4)."""

import random

import pytest

from recoverpy.lib.search.models import Gap, Hit, ScanSettings, Unreadable
from recoverpy.lib.search.query import parse_query
from recoverpy.lib.search.scanner import scan_grouped
from recoverpy.lib.search.tolerant import (
    Coverage,
    IsolationLimits,
    read_unit,
    scan_tolerant,
)
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError

WIDE = IsolationLimits(per_window=10**6, total=10**6, failed_windows=10**6, unreadable_units=10**6)


def media_error():
    return StorageError(ErrorKind.READ_ERROR, Stage.READ)


class Disk:
    """Bytes with unreadable units; records every request."""

    def __init__(self, data, unit, bad=()):
        self.data, self.unit, self.bad = data, unit, set(bad)
        self.calls = []

    def read(self, offset, length):
        assert offset % self.unit == 0, "requests stay aligned"
        assert (offset, length) not in self.calls, "a range is requested once"
        self.calls.append((offset, length))
        first, last = offset // self.unit, -(-(offset + length) // self.unit)
        if any(i in self.bad for i in range(first, last)):
            raise media_error()
        return self.data[offset : offset + length]


def scan(disk, query, block, settings, *, limits=WIDE, confirm=lambda e: None, commits=None):
    coverage = Coverage()
    hits = list(
        scan_tolerant(
            disk.read,
            len(disk.data),
            parse_query(query) if isinstance(query, str) else query,
            block,
            settings,
            unit=disk.unit,
            coverage=coverage,
            confirm=confirm,
            checkpoint=lambda: None,
            commit=(commits.append if commits is not None else lambda _: None),
            limits=limits,
        )
    )
    return hits, coverage.summary()


def oracle(data, readable, needle, block, before, after, cap):
    """Every start whose bytes are all readable; preview bounded by its run."""
    out, seen = [], set()
    cap = min(cap, before + after)
    for s in range(len(data)):
        e = s + len(needle)
        if e > len(data) or data[s:e] != needle or not all(readable[s:e]):
            continue
        if s // block in seen:
            continue
        lo = s
        while lo and readable[lo - 1]:
            lo -= 1
        hi = e
        while hi < len(data) and readable[hi]:
            hi += 1
        a = max(lo, s - before)
        z = min(hi, s + after, a + cap)
        clipped = (lo > 0 and s - before < lo) or (hi < len(data) and s + after > hi)
        out.append(Hit(s, s // block, a, data[a:z], clipped))
        seen.add(s // block)
    return out


def test_random_sources_match_the_oracle_and_report_every_gap():
    rng = random.Random(24120)
    for _ in range(2500):
        unit = rng.choice((1, 2, 4, 8))
        units = rng.randrange(1, 65)
        size = unit * units - (rng.randrange(unit) if unit > 1 else 0)  # partial last unit
        data = bytes(rng.randrange(3) + 65 for _ in range(size))
        bad = {i for i in range(units) if rng.random() < 0.2}
        readable = [i // unit not in bad for i in range(size)]
        needle = bytes(rng.randrange(3) + 65 for _ in range(rng.randrange(1, 6)))
        block = rng.randrange(1, 20)
        settings = ScanSettings(
            chunk_size=unit * rng.randrange(1, 20),
            preview_before=rng.randrange(12),
            preview_after=rng.randrange(12),
            preview_cap=rng.randrange(20),
        )
        disk = Disk(data, unit, bad)
        commits = []
        hits, unreadable = scan(disk, needle.decode(), block, settings, commits=commits)
        assert hits == oracle(
            data, readable, needle, block,
            settings.preview_before, settings.preview_after, settings.preview_cap,
        )
        gaps = [(i * unit, min(size, (i + 1) * unit)) for i in sorted(bad) if i * unit < size]
        merged = []
        for start, end in gaps:
            if merged and merged[-1][1] == start:
                merged[-1] = (merged[-1][0], end)
            else:
                merged.append((start, end))
        assert unreadable.gaps == tuple(Gap(a, b) for a, b in merged)
        assert unreadable.unreadable_bytes == sum(b - a for a, b in merged)
        assert commits == sorted(commits) and (not commits or commits[-1] == size)


def test_without_read_error_it_finds_what_the_normal_scan_finds():
    rng = random.Random(7)
    for _ in range(300):
        data = bytes(rng.choice(b"AB\n") for _ in range(rng.randrange(1, 3000)))
        needle = rng.choice(("A", "AB", "BA", "ABA"))
        block = rng.choice((1, 7, 64, 512))
        settings = ScanSettings(
            chunk_size=rng.choice((64, 512, 1024)),
            preview_before=rng.randrange(40),
            preview_after=rng.randrange(40),
            preview_cap=rng.randrange(80),
        )
        query = parse_query(needle)
        disk = Disk(data, 1)
        tolerant, unreadable = scan(disk, query, block, settings)
        normal = list(
            scan_grouped(
                Disk(data, 1).read, len(data), query, block, settings,
                checkpoint=lambda: None, commit=lambda _: None,
            )
        )
        assert tolerant == normal
        assert unreadable.read_errors == 0 and unreadable.gaps == ()


def test_a_hit_never_spans_a_gap_and_its_preview_is_flagged():
    data = b"..AB.." + b"\x00" * 4 + b"..AB.."
    settings = ScanSettings(chunk_size=8, preview_before=4, preview_after=6, preview_cap=10)
    hits, unreadable = scan(Disk(data, 2, bad={3, 4}), "AB", 1, settings)
    assert unreadable.gaps == (Gap(6, 10),)
    assert hits == [
        Hit(2, 2, 0, b"..AB..", True),  # cut on the right by the gap
        Hit(12, 12, 10, b"..AB..", True),  # cut on the left
    ]
    # Nothing is invented for a gap: its zero bytes are never found.
    zero, _ = scan(Disk(data, 2, bad={3, 4}), "\x00", 1, settings)
    assert zero == []
    bridging, _ = scan(Disk(b"ABCD", 1, bad={1}), "AB", 1, settings)
    assert bridging == []


def test_failed_windows_are_split_left_first_down_to_the_unit():
    disk = Disk(bytes(64), 4, bad={5})
    scan(disk, "A", 1, ScanSettings(chunk_size=32))
    assert disk.calls == [
        (0, 32), (0, 16), (16, 16), (16, 8), (16, 4), (20, 4), (24, 8), (32, 32),
    ]


def test_other_errors_end_the_scan():
    class Disk2(Disk):
        def read(self, offset, length):
            raise StorageError(ErrorKind.SHORT_READ, Stage.READ)

    with pytest.raises(StorageError) as caught:
        scan(Disk2(bytes(64), 4), "A", 1, ScanSettings(chunk_size=32))
    assert caught.value.kind is ErrorKind.SHORT_READ


def test_confirm_can_refuse_the_isolation():
    stop = StorageError(ErrorKind.SOURCE_CHANGED, Stage.IDENTITY)

    def confirm(error):
        assert error.kind is ErrorKind.READ_ERROR
        raise stop

    disk = Disk(bytes(64), 4, bad={0})
    with pytest.raises(StorageError) as caught:
        scan(disk, "A", 1, ScanSettings(chunk_size=32), confirm=confirm)
    assert caught.value is stop and disk.calls == [(0, 32)]


@pytest.mark.parametrize(
    ("limits", "bad", "detail"),
    [
        (IsolationLimits(per_window=2), {0}, "isolation reads"),
        (IsolationLimits(total=3), {0, 10}, "isolation reads"),
        (IsolationLimits(failed_windows=1), {0, 10}, "unreadable windows"),
        (IsolationLimits(unreadable_units=1), {0, 1}, "unreadable units"),
    ],
)
def test_isolation_is_bounded(limits, bad, detail):
    disk = Disk(bytes(4 * 16), 4, bad)
    with pytest.raises(StorageError) as caught:
        scan(disk, "A", 1, ScanSettings(chunk_size=32), limits=limits)
    assert caught.value.kind is ErrorKind.READ_ERROR_LIMIT
    assert caught.value.detail == detail


def test_isolation_time_is_bounded_per_window():
    ticks = iter(range(0, 1000, 10))
    disk = Disk(bytes(64), 4, bad={0})
    with pytest.raises(StorageError) as caught:
        list(
            scan_tolerant(
                disk.read, 64, parse_query("A"), 1, ScanSettings(chunk_size=32), unit=4,
                coverage=Coverage(), confirm=lambda e: None, checkpoint=lambda: None,
                commit=lambda _: None, limits=IsolationLimits(window_seconds=15),
                clock=lambda: next(ticks),
            )
        )
    assert caught.value.detail == "isolation time"


def test_multi_line_queries_and_bad_units_are_refused():
    with pytest.raises(ValueError):
        scan(Disk(bytes(8), 1), "A\nB", 1, ScanSettings(chunk_size=8))
    with pytest.raises(ValueError):
        scan(Disk(bytes(8), 3), "A", 1, ScanSettings(chunk_size=8))
    assert read_unit(1) == 512 and read_unit(4096) == 4096
    with pytest.raises(ValueError):
        read_unit(0)
    with pytest.raises(ValueError):
        IsolationLimits(total=0)
    with pytest.raises(ValueError):
        IsolationLimits(window_seconds=0)


def _limited(bad, limits, size=4 * 16, chunk=32):
    disk = Disk(bytes(size), 4, bad)
    try:
        _, unreadable = scan(disk, "A", 1, ScanSettings(chunk_size=chunk), limits=limits)
    except StorageError as error:
        return error, disk
    return unreadable, disk


def test_each_limit_is_exact():
    # One bad unit in a 32-byte window of 4-byte units: 2 + 2 + 2 child reads.
    done, disk = _limited({0}, IsolationLimits(per_window=6, total=6))
    assert done.gaps == (Gap(0, 4),) and len(disk.calls) == 1 + 6 + 1
    stopped, _ = _limited({0}, IsolationLimits(per_window=5))
    assert stopped.kind is ErrorKind.READ_ERROR_LIMIT and stopped.detail == "isolation reads"
    assert stopped.offset is not None
    stopped, _ = _limited({0, 8}, IsolationLimits(total=11))  # 6 + 6 needed
    assert stopped.detail == "isolation reads" and stopped.offset == 48  # the 12th: [48, 64)
    done, _ = _limited({0, 8}, IsolationLimits(total=12))
    assert done.gaps == (Gap(0, 4), Gap(32, 36))
    # Failed windows: the second may fail, a third may not.
    done, _ = _limited({0, 8}, IsolationLimits(failed_windows=2))
    assert len(done.gaps) == 2
    stopped, _ = _limited({0, 8, 16}, IsolationLimits(failed_windows=2), size=4 * 24)
    assert stopped.detail == "unreadable windows" and stopped.offset == 64
    # Unreadable units: exactly the limit is accepted.
    done, _ = _limited({0, 1}, IsolationLimits(unreadable_units=2))
    assert done.unreadable_bytes == 8 and done.read_errors == 1 + 1 + 2 + 1
    stopped, _ = _limited({0, 1, 2}, IsolationLimits(unreadable_units=2))
    assert stopped.detail == "unreadable units" and stopped.offset == 8


def test_isolation_time_limit_is_exact():
    def run(seconds):
        ticks = iter([0, 0, 0, seconds, seconds, seconds, seconds] + [seconds] * 50)
        disk = Disk(bytes(64), 4, bad={0})
        return list(
            scan_tolerant(
                disk.read, 64, parse_query("A"), 1, ScanSettings(chunk_size=32), unit=4,
                coverage=Coverage(), confirm=lambda e: None, checkpoint=lambda: None,
                commit=lambda _: None, limits=IsolationLimits(window_seconds=10),
                clock=lambda: next(ticks),
            )
        )

    assert run(9.9) == []
    with pytest.raises(StorageError) as caught:
        run(10)
    assert caught.value.detail == "isolation time"


def test_a_wrong_answer_is_a_short_read_at_its_range():
    for answer in (b"\0" * 31, bytearray(32), "x" * 32):
        with pytest.raises(StorageError) as caught:
            list(
                scan_tolerant(
                    lambda o, n, a=answer: a, 64, parse_query("A"), 1, ScanSettings(chunk_size=32),
                    unit=4, coverage=Coverage(), confirm=lambda e: None,
                    checkpoint=lambda: None, commit=lambda _: None,
                )
            )
        error = caught.value
        assert (error.kind, error.stage, error.offset, error.length) == (
            ErrorKind.SHORT_READ, Stage.READ, 0, 32,
        )


@pytest.mark.parametrize(
    ("size", "block", "unit"), [(-1, 1, 4), (1.0, 1, 4), (8, 0, 4), (8, True, 4), (8, 1, 0), (8, 1, 3)]
)
def test_invalid_geometry_is_refused(size, block, unit):
    with pytest.raises(ValueError):
        list(
            scan_tolerant(
                lambda o, n: bytes(n), size, parse_query("A"), block, ScanSettings(chunk_size=8),
                unit=unit, coverage=Coverage(), confirm=lambda e: None,
                checkpoint=lambda: None, commit=lambda _: None,
            )
        )


def test_an_empty_source_completes_and_limits_accept_their_minimum():
    commits = []
    hits = list(
        scan_tolerant(
            lambda o, n: bytes(n), 0, parse_query("A"), 1, ScanSettings(chunk_size=8), unit=4,
            coverage=Coverage(), confirm=lambda e: None, checkpoint=lambda: None,
            commit=commits.append,
        )
    )
    assert hits == [] and commits == [0]
    IsolationLimits(per_window=1, total=1, failed_windows=1, unreadable_units=1, window_seconds=0.5)
    with pytest.raises(ValueError):
        IsolationLimits(per_window=True)


def test_read_errors_are_counted_once_each():
    coverage = Coverage()
    for _ in range(3):
        coverage.record_error()
    coverage.add_gap(0, 4)
    coverage.add_gap(4, 8)
    coverage.add_gap(12, 16)
    assert coverage.summary() == Unreadable(3, 12, (Gap(0, 8), Gap(12, 16)))
