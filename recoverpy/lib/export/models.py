"""Selection models (reference §16.5).

A selected block is an immutable in-memory copy of the bytes actually loaded
when the user pressed Add. Saving never re-reads the source for it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

MAX_SELECTION_BYTES = 16 << 20
MAX_SELECTION_BLOCKS = 32768


@dataclass(frozen=True, slots=True)
class SelectedBlock:
    session_id: int
    source_id: str
    block_index: int
    offset: int
    data: bytes

    @property
    def end(self) -> int:
        return self.offset + len(self.data)


class AddResult(Enum):
    ADDED = "added"
    ALREADY_SELECTED = "already selected"
    CONFLICT = "different bytes already selected for this block"
    OTHER_SOURCE = "the selection belongs to another source"
    OVER_BUDGET = "selection limit reached"
    UNAVAILABLE = "nothing loaded to add"


@dataclass(frozen=True, slots=True)
class SelectionSummary:
    version: int
    count: int
    total_bytes: int
    source_id: str | None
    contiguous: bool
