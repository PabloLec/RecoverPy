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
    needle = query.anchor
    lines = query.lines
    chunk = settings.chunk_size
    before, after = settings.preview_before, settings.preview_after
    cap = min(settings.preview_cap, before + after)
    window = PROXIMITY_BLOCKS * block_size
    last_block = -1
    for position in range(0, size, chunk):
        checkpoint()
        end = min(position + chunk, size)
        lo = max(0, position - before)
        hi = min(size, end + max(len(needle) - 1, after - 1, 0))
        if lines:
            lo = min(lo, position // window * window)
            hi = max(hi, min(size, ((end - 1) // window + 2) * window))
        if hi - lo > MAX_LOGICAL_READ:
            raise StorageError(
                ErrorKind.INVALID_REQUEST, Stage.READ, offset=lo, detail="scan window budget"
            )
        data = read_exact(lo, hi - lo)
        if type(data) is not bytes or len(data) != hi - lo:
            raise StorageError(ErrorKind.SHORT_READ, Stage.READ, offset=lo, length=hi - lo)
        # Skip the rest of a block that already produced its hit.
        cursor = max(position, (last_block + 1) * block_size)
        group, group_ok = -1, False
        while cursor < end:
            checkpoint()
            found = data.find(needle, cursor - lo)
            if found < 0 or found + lo >= end:
                break
            start = found + lo
            block = start // block_size
            if lines:
                current = start // window
                if current != group:
                    group = current
                    a = current * window - lo
                    z = min(size, (current + 2) * window) - lo
                    group_ok = all(data.find(line, a, z) >= 0 for line in lines)
                if not group_ok:
                    # Same predicate for every start in this group.
                    cursor = min(end, (current + 1) * window)
                    continue
            a = max(0, start - before)
            z = min(size, start + after, a + cap)
            yield Hit(start, block, a, data[a - lo : z - lo])
            last_block = block
            cursor = (block + 1) * block_size
        commit(end)
        del data
