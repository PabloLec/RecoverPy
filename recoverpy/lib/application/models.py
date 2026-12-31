"""Immutable application-level models shared with the presentation layer."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from recoverpy.lib.export.models import SaveOutcome, SelectionSummary
from recoverpy.lib.search.capture import CaptureRelation, HitComparison
from recoverpy.lib.search.models import RunSnapshot
from recoverpy.lib.storage.errors import StorageError
from recoverpy.lib.storage.models import DiscoveryReport, HealthState, OpenedInfo
from recoverpy.lib.text.text_processing import UTF8, TextForm


@dataclass(frozen=True, slots=True)
class EnvironmentAdvice:
    """Informative facts about the runtime environment, computed at bootstrap.

    `elevated` is a UX hint only (None when it cannot be determined): access
    to each source is decided by actually opening it, never by this flag.
    """

    platform: str
    raw_devices_supported: bool
    elevated: bool | None


class SaveStart(Enum):
    STARTED = "started"
    BUSY = "a save is already running"
    EMPTY = "nothing is selected"
    REFUSED = "refused"


class SourcePhase(Enum):
    """Lifecycle of the opened source, independent from any search run."""

    EMPTY = "no source"
    OPENING = "opening"
    OPEN = "open"
    CLOSING = "closing"
    FAILED = "open failed"


@dataclass(frozen=True, slots=True)
class Preview:
    """Bytes of one display block, read after the user navigated to it."""

    ticket: int
    session_id: int
    source_id: str
    block_index: int
    offset: int
    data: bytes
    # Set when the preview was opened from a hit: historical vs current bytes.
    comparison: HitComparison | None = None
    # How to show the bytes as text: the encoding of the search, aligned on
    # the hit the navigation started from.
    form: TextForm = UTF8

    @property
    def changed_since_scan(self) -> bool:
        """True when the bytes read now differ from what the scan captured."""
        comparison = self.comparison
        return comparison is not None and CaptureRelation.CHANGED in (
            comparison.anchor,
            comparison.context,
        )


@dataclass(frozen=True, slots=True)
class Surroundings:
    """Consecutive blocks that seem to belong to the same file."""

    first: int
    blocks: tuple[bytes, ...]
    limited: bool = False  # there was more, beyond the number of blocks asked
    unreadable: bool = False  # a block that cannot be read ended the search

    @property
    def indexes(self) -> range:
        return range(self.first, self.first + len(self.blocks))


@dataclass(frozen=True, slots=True)
class ControllerSnapshot:
    phase: SourcePhase
    generation: int
    source: OpenedInfo | None
    health: HealthState | None
    run: RunSnapshot | None
    preview: Preview | None
    preview_pending: bool
    selection: SelectionSummary
    open_error: StorageError | None = None
    preview_error: StorageError | None = None
    # The blocks of text around the preview, once asked for and found.
    surroundings: Surroundings | None = None
    close_error: StorageError | None = None
    discovery: DiscoveryReport | None = None
    discovering: bool = False
    saving: bool = False
    save_outcome: SaveOutcome | None = None

    @property
    def can_search(self) -> bool:
        return (
            self.phase is SourcePhase.OPEN
            and self.health is HealthState.VALID
            and (self.run is None or self.run.state.terminal)
        )
