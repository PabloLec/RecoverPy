"""Pure geometry: view bounds, read planning and exact progress (reference §22.2).

Offsets and sizes are exact Python ints within the signed 64-bit range used by
every native API. `bool` is rejected even though it is an `int` subclass.
"""

from __future__ import annotations

from dataclasses import dataclass

from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError

MAX_OFFSET = (1 << 63) - 1
MAX_LOGICAL_READ = 64 << 20  # one read_at call never allocates more
MAX_NATIVE_TRANSFER = 8 << 20  # largest single transport request
MAX_ALIGNMENT = 1 << 20


def is_uint(value: object, maximum: int = MAX_OFFSET) -> bool:
    return type(value) is int and 0 <= value <= maximum


def _geometry_error(detail: str) -> StorageError:
    return StorageError(ErrorKind.INVALID_GEOMETRY, Stage.OPEN, detail=detail)


@dataclass(frozen=True, slots=True)
class View:
    """A readable window [base, base + size) of a parent of `parent_size` bytes.

    `alignment` is the offset/length granularity the transport requires
    (1 for ordinary files, the logical sector size for raw devices). A raw view
    must be fully aligned: bytes outside the view are never read.
    """

    parent_size: int
    base: int
    size: int
    alignment: int = 1

    def __post_init__(self) -> None:
        if not all(is_uint(x) for x in (self.parent_size, self.base, self.size)):
            raise _geometry_error("bounds outside signed 64-bit range")
        if not is_uint(self.alignment, MAX_ALIGNMENT) or self.alignment == 0:
            raise _geometry_error("alignment out of budget")
        if self.base > self.parent_size or self.size > self.parent_size - self.base:
            raise _geometry_error("view exceeds parent")
        if any(x % self.alignment for x in (self.parent_size, self.base, self.size)):
            raise _geometry_error("unaligned view")


@dataclass(frozen=True, slots=True)
class Segment:
    """One native transfer: read [offset, offset + length) of the parent and
    keep the slice [start, end) of what it returns."""

    offset: int
    length: int
    start: int
    end: int


def plan_read(
    view: View, offset: int, length: int, *, exact: bool = False
) -> tuple[Segment, ...]:
    """Split a logical read of the view into aligned, bounded native transfers.

    `read_at` semantics clip at the end of the view; `exact` refuses any range
    that does not fit. Errors are raised before any I/O.
    """
    if not is_uint(offset) or not is_uint(length, MAX_LOGICAL_READ) or offset > view.size:
        raise StorageError(
            ErrorKind.OUT_OF_RANGE, Stage.READ, offset=offset if is_uint(offset) else None
        )
    left = view.size - offset
    if exact and length > left:
        raise StorageError(ErrorKind.OUT_OF_RANGE, Stage.READ, offset=offset, length=length)
    count = min(length, left)
    if count == 0:
        return ()
    alignment = view.alignment
    begin = view.base + offset
    end = begin + count
    lo = begin // alignment * alignment
    hi = (end + alignment - 1) // alignment * alignment
    if not view.base <= lo < hi <= view.base + view.size:
        raise StorageError(
            ErrorKind.INVALID_GEOMETRY, Stage.READ, offset=offset, length=length
        )
    limit = MAX_NATIVE_TRANSFER // alignment * alignment
    return tuple(
        Segment(
            position,
            min(limit, hi - position),
            max(begin, position) - position,
            min(end, position + limit) - position,
        )
        for position in range(lo, hi, limit)
    )


def progress_percent(frontier: int, size: int, *, completed: bool) -> int:
    """Integer progress bar value: 100 only for a verified completion.

    Computed with exact integers: a float ratio can round to 1.0 near 2**63.
    """
    if completed:
        return 100
    if size <= 0:
        return 0
    return min(99, (100 * frontier) // size)
