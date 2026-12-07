"""Search result model (pure data, no Textual widgets)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SearchResult:
    """One displayed hit: the printable preview line and its block index.

    `inode` is the historical v2 name of the display block index
    (match offset // block size); it is not a filesystem inode.
    """

    line: str
    inode: int
