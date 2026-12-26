"""Grouped exact scanner (reference §16.5, §19.2–19.3).

Yields the first accepted match of each display block, in offset order. A
match is accepted when the anchor bytes start there and, for a multi-line
query, every line is present (as bytes, any order) in the proximity window
[g*W, min(size, (g+2)*W)) with W = 8 * block size and g = start // W.

Contract with the caller:
- `read_exact` is called once per window, outside any pause; the scanner
  never holds a source lease across a `yield` or a checkpoint;
- a yielded hit is pending until the caller resumes the generator: the
  window frontier is only committed after every hit of the window has been
  resumed (admitted), so the scan never restarts from an estimated offset;
- `checkpoint` may block (pause) or raise (stop); it runs between windows and
  between candidate matches, never during a native read.
"""

from __future__ import annotations

from collections.abc import Callable, Generator

from recoverpy.lib.search.models import Hit, ScanSettings
from recoverpy.lib.search.needle import Needle, Window
from recoverpy.lib.search.query import SearchQuery
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.geometry import MAX_LOGICAL_READ

PROXIMITY_BLOCKS = 8


def scan_grouped(
    read_exact: Callable[[int, int], bytes],
    size: int,
    query: SearchQuery,
    block_size: int,
    settings: ScanSettings,
    *,
    checkpoint: Callable[[], None],
    commit: Callable[[int], None],
) -> Generator[Hit]:
    if type(size) is not int or size < 0:
        raise ValueError("size")
    if type(block_size) is not int or block_size <= 0:
        raise ValueError("block_size")
    plan = _Plan(size, query, block_size, settings)
    last_block = -1
    for position in range(0, size, settings.chunk_size):
        checkpoint()
        end = min(position + settings.chunk_size, size)
        window = plan.read(read_exact, position, end)
        # Skip the rest of a block that already produced its hit.
        cursor = max(position, (last_block + 1) * block_size)
        while cursor < end:
            checkpoint()
            start = window.find(query.anchor_needle, cursor, end)
            if start is None:
                break
            if not window.lines_near(start):
                # Same predicate for every start of this proximity group.
                cursor = min(end, plan.group_end(start))
                continue
            block = start // block_size
            yield window.hit(start, block)
            last_block = block
            cursor = (block + 1) * block_size
        commit(end)
        del window


class _Plan:
    """The geometry of a scan: which bytes each chunk needs."""

    def __init__(self, size: int, query: SearchQuery, block_size: int, settings: ScanSettings) -> None:
        self.size = size
        self.query = query
        self.before = settings.preview_before
        self.after = settings.preview_after
        self.preview_cap = min(settings.preview_cap, self.before + self.after)
        self.proximity = PROXIMITY_BLOCKS * block_size  # W

    def group_end(self, start: int) -> int:
        return (start // self.proximity + 1) * self.proximity

    def read(self, read_exact: Callable[[int, int], bytes], position: int, end: int) -> _Window:
        """Read the chunk [position, end) with what its matches need around
        them: preview context, the anchor overlap, and the proximity groups
        of a multi-line query."""
        lo = max(0, position - self.before)
        hi = min(self.size, end + max(len(self.query.anchor) - 1, self.after - 1, 0))
        if self.query.lines:
            w = self.proximity
            lo = min(lo, position // w * w)
            hi = max(hi, min(self.size, ((end - 1) // w + 2) * w))
        if hi - lo > MAX_LOGICAL_READ:
            raise StorageError(
                ErrorKind.INVALID_REQUEST, Stage.READ, offset=lo, detail="scan window budget"
            )
        data = read_exact(lo, hi - lo)
        if type(data) is not bytes or len(data) != hi - lo:
            raise StorageError(ErrorKind.SHORT_READ, Stage.READ, offset=lo, length=hi - lo)
        return _Window(self, lo, data)


class _Window:
    """Bytes [origin, origin + len(data)) of the source, in absolute offsets."""

    def __init__(self, plan: _Plan, origin: int, data: bytes) -> None:
        self._plan = plan
        self._origin = origin
        self._data = Window(data)
        self._group = -1
        self._group_ok = False

    def find(self, needle: Needle, cursor: int, end: int) -> int | None:
        """Absolute offset of the next `needle` starting in [cursor, end)."""
        found = self._data.find(needle, cursor - self._origin)
        if found < 0 or found + self._origin >= end:
            return None
        return found + self._origin

    def lines_near(self, start: int) -> bool:
        """Every query line is in the proximity window [g*W, (g+2)*W) of
        `start` (always true for a single-line query)."""
        lines = self._plan.query.line_needles
        if not lines:
            return True
        w = self._plan.proximity
        group = start // w
        if group != self._group:
            self._group = group
            first = group * w - self._origin
            last = min(self._plan.size, (group + 2) * w) - self._origin
            self._group_ok = all(self._data.find(line, first, last) >= 0 for line in lines)
        return self._group_ok

    def hit(self, start: int, block: int) -> Hit:
        plan = self._plan
        first = max(0, start - plan.before)
        last = min(plan.size, start + plan.after, first + plan.preview_cap)
        return Hit(start, block, first, self._data.data[first - self._origin : last - self._origin])
