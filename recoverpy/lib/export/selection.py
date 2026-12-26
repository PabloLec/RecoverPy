"""Bounded selection of captured blocks (reference §16.5, §20.4).

Budgets: 16 MiB of block bytes and 32768 blocks. A refused Add never purges
anything. Blocks of different sources are never mixed. Re-adding the same
block with the same bytes is a no-op; different bytes need an explicit
replacement. The selection survives a source invalidation or a result purge.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from itertools import pairwise

from recoverpy.lib.export.models import (
    MAX_SELECTION_BLOCKS,
    MAX_SELECTION_BYTES,
    AddResult,
    SelectedBlock,
    SelectionSummary,
)


class Selection:
    """Owned by the controller (UI thread); not thread-safe."""

    def __init__(
        self, *, max_bytes: int = MAX_SELECTION_BYTES, max_blocks: int = MAX_SELECTION_BLOCKS
    ) -> None:
        self._max_bytes = max_bytes
        self._max_blocks = max_blocks
        self._blocks: dict[int, SelectedBlock] = {}
        self._bytes = 0
        self._version = 0
        self._summary: SelectionSummary | None = None

    def add(self, block: SelectedBlock, *, replace: bool = False) -> AddResult:
        return self.add_all((block,), replace=replace)

    def add_all(self, blocks: Sequence[SelectedBlock], *, replace: bool = False) -> AddResult:
        """Add different blocks of one source: all of them, or none."""
        if self._blocks and blocks:
            first = next(iter(self._blocks.values()))
            if (first.session_id, first.source_id) != (blocks[0].session_id, blocks[0].source_id):
                return AddResult.OTHER_SOURCE
        added: dict[int, SelectedBlock] = {}
        size, count = self._bytes, len(self._blocks)
        for block in blocks:
            current = self._blocks.get(block.block_index)
            if current is None:
                count += 1
            elif current.data == block.data and current.offset == block.offset:
                continue
            elif not replace:
                return AddResult.CONFLICT
            else:
                size -= len(current.data)
            size += len(block.data)
            added[block.block_index] = block
        if not added:
            return AddResult.ALREADY_SELECTED
        if size > self._max_bytes or count > self._max_blocks:
            return AddResult.OVER_BUDGET
        self._blocks.update(added)
        self._bytes = size
        self._version += 1
        return AddResult.ADDED

    def room(self, block_size: int, session_id: int) -> int:
        """How many more blocks of this size and session can be selected; those
        of another session have to leave first."""
        used, count = self._bytes, len(self._blocks)
        if count and next(iter(self._blocks.values())).session_id != session_id:
            used = count = 0
        return min((self._max_bytes - used) // block_size, self._max_blocks - count)

    def remove(self, block_indexes: Iterable[int]) -> bool:
        """True if at least one of these blocks was selected."""
        removed = [self._blocks.pop(i) for i in block_indexes if i in self._blocks]
        if removed:
            self._bytes -= sum(len(block.data) for block in removed)
            self._version += 1
        return bool(removed)

    def clear(self) -> None:
        if self._blocks:
            self._blocks.clear()
            self._bytes = 0
            self._version += 1

    def contains(self, session_id: int, block_index: int) -> bool:
        """True when `block_index` of that session (not of another one) is selected."""
        block = self._blocks.get(block_index)
        return block is not None and block.session_id == session_id

    def blocks(self) -> tuple[SelectedBlock, ...]:
        """Blocks in offset order (immutable snapshot)."""
        return tuple(self._blocks[i] for i in sorted(self._blocks))

    def summary(self) -> SelectionSummary:
        """Asked many times a second: computed again only after a change."""
        if self._summary is None or self._summary.version != self._version:
            self._summary = self._summarize()
        return self._summary

    def _summarize(self) -> SelectionSummary:
        blocks = self.blocks()
        contiguous = all(a.end == b.offset for a, b in pairwise(blocks))
        return SelectionSummary(
            version=self._version,
            count=len(blocks),
            total_bytes=self._bytes,
            source_id=blocks[0].source_id if blocks else None,
            contiguous=contiguous,
            source_kind=blocks[0].source_kind if blocks else None,
        )
