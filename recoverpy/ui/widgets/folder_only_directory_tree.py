"""DirectoryTree specialization that only exposes folders as selectable nodes."""

from collections.abc import Iterable
from pathlib import Path

from textual.widgets import DirectoryTree


class FolderOnlyDirectoryTree(DirectoryTree):
    """DirectoryTree wrapper that only shows directories."""

    # Single-width glyphs render consistently across terminals (emoji do not).
    ICON_NODE = "▸ "
    ICON_NODE_EXPANDED = "▾ "

    def filter_paths(self, paths: Iterable[Path]) -> Iterable[Path]:
        return [path for path in paths if path.is_dir()]
