"""Search domain models (reference §16.4, §20.5)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from recoverpy.lib.storage.errors import StorageError

HIT_ACCOUNTING_OVERHEAD = 192
MAX_PREVIEW_BYTES = 4096
MAX_PAGE_SIZE = 200
# Results in transit, and taken at each poll (20 per second): a search with many
# results waits for the interface beyond that.
RESULTS_PER_POLL = 2048


@dataclass(frozen=True, slots=True)
class Hit:
    """First accepted match of a display block.

    `preview` is the exact bytes [preview_offset, preview_offset + len) read
    during the scan; it is a historical capture, never re-read. `clipped`
    means an unreadable range cut the preview (only when the scan skipped
    unreadable ranges).
    """

    offset: int
    block_index: int
    preview_offset: int
    preview: bytes
    clipped: bool = False

    @property
    def cost(self) -> int:
        """Accounting cost for the retention budget (not an exact RSS)."""
        return HIT_ACCOUNTING_OVERHEAD + len(self.preview)


class Encoding(Enum):
    UTF8 = "UTF-8"
    UTF16LE = "UTF-16 LE"
    UTF16BE = "UTF-16 BE"
    CP1252 = "Windows-1252"
    HEX = "Hex bytes"

    @property
    def codec(self) -> str:
        """Python codec that reads found bytes as text (hex: shown as UTF-8)."""
        return _CODECS[self]

    @property
    def unit(self) -> int:
        """Bytes per code unit: the parity that matters when decoding."""
        return 2 if self in (Encoding.UTF16LE, Encoding.UTF16BE) else 1


_CODECS = {
    Encoding.UTF8: "utf-8",
    Encoding.UTF16LE: "utf-16-le",
    Encoding.UTF16BE: "utf-16-be",
    Encoding.CP1252: "cp1252",
    Encoding.HEX: "utf-8",
}


@dataclass(frozen=True, slots=True)
class SearchTerms:
    """What the user asked for, as typed."""

    text: str
    encoding: Encoding = Encoding.UTF8
    ignore_case: bool = False


@dataclass(frozen=True, slots=True)
class Gap:
    """Unreadable bytes [start, end) of the source, at this attempt."""

    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Unreadable:
    """Read errors met by a scan that skips unreadable ranges, and the
    ranges it could not read. A range read after a failed larger request
    is not a gap, but its error still counts."""

    read_errors: int = 0
    unreadable_bytes: int = 0
    gaps: tuple[Gap, ...] = ()


@dataclass(frozen=True, slots=True)
class ScanSettings:
    chunk_size: int = 1 << 20
    preview_before: int = 256
    preview_after: int = 256
    preview_cap: int = 512

    def __post_init__(self) -> None:
        if type(self.chunk_size) is not int or not 0 < self.chunk_size <= 16 << 20:
            raise ValueError("chunk_size")
        values = (self.preview_before, self.preview_after, self.preview_cap)
        if any(type(v) is not int or v < 0 for v in values):
            raise ValueError("preview bounds")
        if self.preview_cap > MAX_PREVIEW_BYTES:
            raise ValueError("preview_cap")


@dataclass(frozen=True, slots=True)
class RetentionBudget:
    max_items: int = 50_000
    max_bytes: int = 32 << 20
    queue_size: int = RESULTS_PER_POLL

    def __post_init__(self) -> None:
        values = (self.max_items, self.max_bytes, self.queue_size)
        if any(type(v) is not int or v <= 0 for v in values):
            raise ValueError("budget")


class ScanState(Enum):
    RUNNING = "running"
    PAUSING = "pausing"
    PAUSED = "paused"
    PAUSED_LIMIT = "paused (result limit)"
    CANCELLING = "stopping"
    COMPLETED = "completed"
    COMPLETED_WITH_GAPS = "completed, some ranges unreadable"
    CANCELLED = "cancelled"
    FAILED = "failed"

    @property
    def terminal(self) -> bool:
        return self in _TERMINAL


_TERMINAL = frozenset(
    {ScanState.COMPLETED, ScanState.COMPLETED_WITH_GAPS, ScanState.CANCELLED, ScanState.FAILED}
)


@dataclass(frozen=True, slots=True)
class ResultCounters:
    """`admitted == discarded + retained + queued` at every snapshot."""

    admitted: int
    discarded: int
    retained: int
    queued: int


@dataclass(frozen=True, slots=True)
class ResultPage:
    retention_epoch: int
    number: int
    rows: tuple[Hit, ...]


@dataclass(frozen=True, slots=True)
class ResultRow:
    """A result, and how many identical ones it stands for (itself included)."""

    hit: Hit
    copies: int = 1


@dataclass(frozen=True, slots=True)
class ViewPage:
    """One page of what the user chose to see. Within a version, rows are only
    added at the end, and copies only increase."""

    version: int
    number: int
    rows: tuple[ResultRow, ...]
    total: int  # rows of all the pages
    examined: int  # retained results already sorted out


@dataclass(frozen=True, slots=True)
class RunSnapshot:
    run_id: int
    session_id: int
    state: ScanState
    frontier: int
    size: int
    progress: int
    counters: ResultCounters
    retention_epoch: int
    error: StorageError | None = None
    # None for a normal scan; what could not be read when skipping ranges.
    unreadable: Unreadable | None = None

    @property
    def limit_reached(self) -> bool:
        return self.state is ScanState.PAUSED_LIMIT
