"""Search through unreadable ranges, on explicit request only (reference §24.4).

The normal scan (`scanner.scan_grouped`) stops at the first read error. This
one is started by the user after such a failure: when a window cannot be
read, it is split in two aligned halves, left first, down to the minimum
read unit; a unit that still fails is an unreadable range (a gap). Nothing
is ever invented for a gap: no zero, no padding, and no match spans it.

Rules kept from the reference:
- only a read error of the media (`ErrorKind.READ_ERROR`) is isolated, and
  only while the source is still the one that was opened (`confirm`); any
  other failure ends the scan as before;
- each range is requested once: no retry of the same bytes;
- the isolation is bounded (child reads per window and in total, failed
  windows, unreadable units, time spent per window); beyond, the scan ends
  with `ErrorKind.READ_ERROR_LIMIT` instead of hammering a failing disk;
- single-line queries only: a multi-line match needs every line in a
  proximity window, which a gap makes undecidable.

Hits are the same as the normal scan's when nothing fails: the first match of
each display block, with the same preview bounds. A preview that a gap cuts
is shorter and flagged `clipped`.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from dataclasses import dataclass
from threading import Lock
from time import monotonic

from recoverpy.lib.search.models import Gap, Hit, ScanSettings, Unreadable
from recoverpy.lib.search.needle import Needle, Window
from recoverpy.lib.search.query import SearchQuery
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError

MIN_UNIT = 512


@dataclass(frozen=True, slots=True)
class IsolationLimits:
    per_window: int = 64
    total: int = 256
    failed_windows: int = 16
    unreadable_units: int = 128
    window_seconds: float = 15.0

    def __post_init__(self) -> None:
        counts = (self.per_window, self.total, self.failed_windows, self.unreadable_units)
        if any(type(v) is not int or v <= 0 for v in counts):
            raise ValueError("isolation limits")
        if not self.window_seconds > 0:
            raise ValueError("window_seconds")


class Coverage:
    """What the tolerant scan could not read, written by the producer and
    read by the UI thread (bounded by `IsolationLimits.unreadable_units`)."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._read_errors = 0
        self._bytes = 0
        self._gaps: list[Gap] = []

    def record_error(self) -> None:
        with self._lock:
            self._read_errors += 1

    def add_gap(self, start: int, end: int) -> None:
        with self._lock:
            self._bytes += end - start
            if self._gaps and self._gaps[-1].end == start:
                self._gaps[-1] = Gap(self._gaps[-1].start, end)
            else:
                self._gaps.append(Gap(start, end))

    def summary(self) -> Unreadable:
        with self._lock:
            return Unreadable(self._read_errors, self._bytes, tuple(self._gaps))


def read_unit(alignment: int) -> int:
    """Smallest range isolated: the device's logical sector, 512 bytes for a file."""
    if type(alignment) is not int or alignment <= 0:
        raise ValueError("alignment")
    return max(alignment, MIN_UNIT)


def _limit(detail: str, offset: int) -> StorageError:
    return StorageError(ErrorKind.READ_ERROR_LIMIT, Stage.READ, offset=offset, detail=detail)


def scan_tolerant(
    read_exact: Callable[[int, int], bytes],
    size: int,
    query: SearchQuery,
    block_size: int,
    settings: ScanSettings,
    *,
    unit: int,
    coverage: Coverage,
    confirm: Callable[[StorageError], None],
    checkpoint: Callable[[], None],
    commit: Callable[[int], None],
    limits: IsolationLimits | None = None,
    clock: Callable[[], float] = monotonic,
) -> Generator[Hit]:
    """Like `scan_grouped`, for a single-line query, isolating read errors.

    `confirm(error)` runs after each media read error, before any split: it
    raises when the error must end the scan (stop requested, source no
    longer valid). `commit(offset)` receives the offset below which every
    match start was evaluated and its hit resumed (admitted).
    """
    if query.lines:
        raise ValueError("a multi-line query cannot skip unreadable ranges")
    if type(size) is not int or size < 0:
        raise ValueError("size")
    if type(block_size) is not int or block_size <= 0:
        raise ValueError("block_size")
    if type(unit) is not int or unit <= 0 or settings.chunk_size % unit:
        raise ValueError("unit")
    limits = limits or IsolationLimits()
    matcher = _Matcher(query.anchor_needle, block_size, settings, checkpoint)
    extra = failed_windows = unreadable_units = 0
    for start in range(0, size, settings.chunk_size):
        checkpoint()
        started, used = clock(), 0
        pending = [(start, min(size, start + settings.chunk_size), False)]
        while pending:
            checkpoint()
            lo, hi, child = pending.pop()
            if child:
                if used >= limits.per_window or extra >= limits.total:
                    raise _limit("isolation reads", lo)
                if clock() - started >= limits.window_seconds:
                    raise _limit("isolation time", lo)
                used += 1
                extra += 1
            data: bytes | None
            try:
                data = read_exact(lo, hi - lo)
            except StorageError as error:
                if error.kind is not ErrorKind.READ_ERROR:
                    raise
                confirm(error)
                coverage.record_error()
                if not child:
                    failed_windows += 1
                    if failed_windows > limits.failed_windows:
                        raise _limit("unreadable windows", lo) from None
                if hi - lo > unit:
                    units = -(-(hi - lo) // unit)
                    middle = lo + units // 2 * unit
                    pending += [(middle, hi, True), (lo, middle, True)]
                    continue
                if unreadable_units >= limits.unreadable_units:
                    raise _limit("unreadable units", lo) from None
                unreadable_units += 1
                coverage.add_gap(lo, hi)
                data = None
            if data is not None and (type(data) is not bytes or len(data) != hi - lo):
                raise StorageError(ErrorKind.SHORT_READ, Stage.READ, offset=lo, length=hi - lo)
            yield from matcher.feed(lo, hi, data)
            commit(matcher.cursor)
    yield from matcher.finish()
    commit(matcher.cursor)


class _Matcher:
    """First match per display block over contiguous segments, gap-aware.

    Keeps the bytes of the current readable run that a future hit may still
    need: `before` bytes of preview context and a right overlap of
    max(len(anchor) - 1, after - 1) bytes, never across a gap.
    """

    def __init__(
        self, anchor: Needle, block_size: int, settings: ScanSettings, checkpoint: Callable[[], None]
    ) -> None:
        self._anchor = anchor
        self._block = block_size
        self._before = settings.preview_before
        self._after = settings.preview_after
        self._cap = min(settings.preview_cap, self._before + self._after)
        self._right = max(len(anchor) - 1, self._after - 1, 0)
        self._checkpoint = checkpoint
        self._buffer = Window(b"")
        self._base = 0  # offset of _buffer[0]
        self._run = 0  # first offset of the current readable run
        self.cursor = 0  # every start below it was evaluated
        self._end = 0  # end of the bytes fed so far
        self._last_block = -1

    def feed(self, start: int, end: int, data: bytes | None) -> Generator[Hit]:
        if start != self._end or end <= start:
            raise ValueError("segments must be contiguous")
        if data is None:
            yield from self._owned(self._end, gap_after=True)
            self._buffer = Window(b"")
            self._base = self._run = self.cursor = self._end = end
            return
        self._buffer = Window(self._buffer.data + data)
        self._end = end
        yield from self._owned(max(self.cursor, end - self._right), gap_after=False)

    def finish(self) -> Generator[Hit]:
        """End of the source reached: evaluate the last starts."""
        yield from self._owned(self._end, gap_after=False)

    def _owned(self, limit: int, *, gap_after: bool) -> Generator[Hit]:
        while self.cursor < limit:
            self._checkpoint()
            found = self._buffer.find(self._anchor, self.cursor - self._base)
            if found < 0 or self._base + found >= limit:
                break
            start = self._base + found
            block = start // self._block
            if block != self._last_block:
                first = max(self._run, start - self._before)
                last = min(self._end, start + self._after, first + self._cap)
                clipped = (self._run > 0 and start - self._before < self._run) or (
                    gap_after and start + self._after > self._end
                )
                preview = self._buffer.data[first - self._base : last - self._base]
                self._last_block = block
                self.cursor = min(limit, (block + 1) * self._block)
                yield Hit(start, block, first, preview, clipped)
            else:
                self.cursor = min(limit, (block + 1) * self._block)
        self.cursor = limit
        keep = max(self._run, self.cursor - self._before)
        self._buffer = Window(self._buffer.data[keep - self._base :])
        self._base = keep
