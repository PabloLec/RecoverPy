"""Selection models (reference §16.5).

A selected block is an immutable in-memory copy of the bytes actually loaded
when the user pressed Add. Saving never re-reads the source for it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from recoverpy.lib.storage.errors import StorageError
from recoverpy.lib.storage.models import SourceKind
from recoverpy.lib.text.text_processing import UTF8, TextForm

MAX_SELECTION_BYTES = 16 << 20
MAX_SELECTION_BLOCKS = 32768


@dataclass(frozen=True, slots=True)
class SelectedBlock:
    session_id: int
    source_id: str
    block_index: int
    offset: int
    data: bytes
    source_kind: SourceKind = SourceKind.IMAGE
    form: TextForm = UTF8  # how a text export reads these bytes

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
    source_kind: SourceKind | None = None


class ExportFormat(Enum):
    TEXT = "text"  # historical interpretation: UTF-8 decode, invalid bytes dropped
    BINARY = "binary"  # exact bytes of a contiguous selection

    @property
    def extension(self) -> str:
        return "txt" if self is ExportFormat.TEXT else "bin"


class SaveKind(Enum):
    NOT_CREATED = "not created"
    PARTIAL = "partially written"
    COMPLETE_UNCONFIRMED = "written, not confirmed"
    SAVED = "saved"


@dataclass(frozen=True, slots=True)
class SaveOutcome:
    """Result of one save job. `path` is only set when the created file was
    still confirmed at the end; `written` counts bytes accepted by the OS."""

    kind: SaveKind
    format: ExportFormat
    expected: int
    written: int
    path: str | None
    selection_version: int
    error: StorageError | None = None
    # Set when the destination needs a consent: digest of the evidence shown.
    confirmation: str | None = None
