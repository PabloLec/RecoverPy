"""Bounded selection of captured blocks (reference §16.5, §20.4).

Budgets: 16 MiB of block bytes and 32768 blocks. A refused Add never purges
anything. Blocks of different sources are never mixed. Re-adding the same
block with the same bytes is a no-op; different bytes need an explicit
replacement. The selection survives a source invalidation or a result purge.
"""

from __future__ import annotations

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

    def add(self, block: SelectedBlock, *, replace: bool = False) -> AddResult:
        if self._blocks:
            first = next(iter(self._blocks.values()))
            if (first.session_id, first.source_id) != (block.session_id, block.source_id):
                return AddResult.OTHER_SOURCE
        current = self._blocks.get(block.block_index)
        if current is not None:
            if current.data == block.data and current.offset == block.offset:
                return AddResult.ALREADY_SELECTED
            if not replace:
                return AddResult.CONFLICT
        freed = len(current.data) if current is not None else 0
        count = len(self._blocks) + (0 if current is not None else 1)
        if self._bytes - freed + len(block.data) > self._max_bytes or count > self._max_blocks:
            return AddResult.OVER_BUDGET
        self._blocks[block.block_index] = block
        self._bytes += len(block.data) - freed
        self._version += 1
        return AddResult.ADDED

    def remove(self, block_index: int) -> bool:
        block = self._blocks.pop(block_index, None)
        if block is None:
            return False
        self._bytes -= len(block.data)
        self._version += 1
        return True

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
