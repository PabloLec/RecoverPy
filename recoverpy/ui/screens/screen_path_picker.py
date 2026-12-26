"""Pick an image file to open or a destination folder (returns via dismiss).

Any location is reachable (reference §6.2): the path can be typed or pasted,
the tree can go up to the filesystem root, and a list of places given by the
application leads to the other disks. The chosen path is returned verbatim; it
is validated when it is used (open or save), never here.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterable
from pathlib import Path
from typing import ClassVar, Literal

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import DirectoryTree, Input, Select

from recoverpy.lib.text.text_processing import printable_label
from recoverpy.ui import motion
from recoverpy.ui.host import host
from recoverpy.ui.widgets.actions import Action, ActionBar, Keys
from recoverpy.ui.widgets.rounded import Card, RoundInput
from recoverpy.ui.widgets.top_bar import TopBar

PickMode = Literal["file", "directory"]


class _Tree(DirectoryTree):
    # Single-width glyphs render consistently across terminals (emoji do not).
    ICON_NODE = "▸ "
    ICON_NODE_EXPANDED = "▾ "
    ICON_FILE = "  "

    def __init__(self, path: str, *, folders_only: bool, **kwargs: object) -> None:
        super().__init__(path, **kwargs)  # type: ignore[arg-type]
        self._folders_only = folders_only

    def filter_paths(self, paths: Iterable[Path]) -> Iterable[Path]:
        """Hidden files and folders are not listed; their path can be typed."""
        return [
            path
            for path in paths
            if not path.name.startswith(".") and (not self._folders_only or path.is_dir())
        ]


class PathPickerScreen(Screen[str | None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+s", "confirm", "Use this folder", priority=True),
        Binding("backspace", "up", "Parent folder"),
        Binding("escape", "cancel", "Cancel", priority=True),
    ]

    def __init__(self, mode: PickMode, start: str | None = None) -> None:
        super().__init__(name=f"pick-{mode}")
        self._mode: PickMode = mode
        self._start = start or str(Path.home())
        # The folder shown is the one chosen, until another one is.
        self._selected = self._start

    def compose(self) -> ComposeResult:
        directory = self._mode == "directory"
        self._path_input = RoundInput(value=self._start, id="path-input")
        self._places = Select[str]([], prompt="Places", id="path-places", allow_blank=True)
        yield TopBar()
        with Vertical(classes="page"):
            with (
                Card(title="Folder" if directory else "Disk image", id="path-card"),
                Horizontal(id="path-row"),
            ):
                yield self._path_input
                yield self._places
            with Card(id="tree-card"):
                yield _Tree(self._start, folders_only=directory, id="path-tree")
        yield ActionBar(
            Action("confirm", "Use this folder", "^s", "primary"),
            Action("up", "Parent folder", "⌫"),
            Action("cancel", "Cancel", "esc"),
        )
        yield Keys()

    async def on_mount(self) -> None:
        self.query_one(DirectoryTree).focus()
        motion.rise_in(self.query(".card"))
        self.run_worker(self._load_places(), exclusive=True, group="places")

    async def _load_places(self) -> None:
        folders = await asyncio.to_thread(host(self).places)
        self._places.set_options((printable_label(folder), folder) for folder in folders)

    def _select(self, path: str) -> None:
        self._selected = path
        self._path_input.value = path

    # ------------------------------------------------------------- navigation
    async def _navigate(self, path: str) -> None:
        """Show `path` in the tree (folder) or pick it (file mode)."""
        if not path:
            return
        if await asyncio.to_thread(os.path.isdir, path):
            self.query_one(DirectoryTree).path = path
            self._select(path)
        elif self._mode == "file" and await asyncio.to_thread(os.path.isfile, path):
            self.dismiss(path)
        else:
            self.notify("This is not a folder that can be opened.", severity="warning")

    @on(Input.Submitted, "#path-input")
    async def _path_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        await self._navigate(event.value)

    @on(Select.Changed, "#path-places")
    async def _place_chosen(self, event: Select.Changed) -> None:
        event.stop()
        if isinstance(event.value, str):
            await self._navigate(event.value)

    async def action_up(self) -> None:
        """Show the parent folder (the root, or a drive root, has none)."""
        if self.focused is self._path_input:
            return  # backspace edits the path field
        current = Path(self.query_one(DirectoryTree).path)
        if current.parent != current:
            await self._navigate(str(current.parent))

    def on_directory_tree_directory_selected(
        self, event: DirectoryTree.DirectorySelected
    ) -> None:
        event.stop()
        if self._mode == "directory":
            self._select(str(event.path))

    def on_directory_tree_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        event.stop()
        if self._mode == "file":
            self.dismiss(str(event.path))

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # An image is chosen in the tree, a folder also needs this action.
        return action != "confirm" or self._mode == "directory"

    async def action_confirm(self) -> None:
        typed = self._path_input.value
        if typed != self._selected:
            await self._navigate(typed)  # typed without Enter: check it first
        if typed == self._selected:
            self.dismiss(self._selected)

    def action_cancel(self) -> None:
        self.dismiss(None)
