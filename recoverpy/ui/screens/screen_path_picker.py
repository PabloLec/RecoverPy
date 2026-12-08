"""Pick an image file to open or a destination folder (returns via dismiss).

Any location is reachable (reference §6.2): the path can be typed or pasted,
the tree can go up to the filesystem root, and a list of places offers the
home folder, the root and the usual mount folders (other drives on Windows)
so that a USB stick or a second disk can be chosen. The chosen path is
returned verbatim; it is validated when it is used (open or save), never
here.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import ClassVar, Literal

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, HorizontalGroup, Vertical
from textual.content import Content
from textual.screen import Screen
from textual.widgets import Button, DirectoryTree, Footer, Header, Input, Label, Select

from recoverpy.lib.text.text_processing import printable_label
from recoverpy.ui import motion

PickMode = Literal["file", "directory"]


def candidate_places(platform: str, home: str, user: str | None) -> list[str]:
    """Folders worth a shortcut, most useful first; existence is not checked."""
    if platform == "win32":
        listdrives = getattr(os, "listdrives", None)  # Python 3.12+
        drives = list(listdrives()) if listdrives is not None else []
        return [home, *drives]
    places = [home, "/"]
    if platform == "darwin":
        places.append("/Volumes")
    else:
        if user:
            places.append(f"/run/media/{user}")
            places.append(f"/media/{user}")
        places += ["/media", "/mnt"]
    return places


def _existing_folders(paths: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    folders: list[str] = []
    for path in paths:
        if path not in seen and os.path.isdir(path):
            seen.add(path)
            folders.append(path)
    return folders


class _Tree(DirectoryTree):
    # Single-width glyphs render consistently across terminals (emoji do not).
    ICON_NODE = "▸ "
    ICON_NODE_EXPANDED = "▾ "

    def __init__(self, path: str, *, folders_only: bool, **kwargs: object) -> None:
        super().__init__(path, **kwargs)  # type: ignore[arg-type]
        self._folders_only = folders_only

    def filter_paths(self, paths: Iterable[Path]) -> Iterable[Path]:
        if not self._folders_only:
            return paths
        return [path for path in paths if path.is_dir()]


class PathPickerScreen(Screen[str | None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "cancel", "Cancel", priority=True),
        Binding("backspace", "up", "Parent folder"),
    ]

    def __init__(self, mode: PickMode, start: str | None = None) -> None:
        super().__init__(name=f"pick-{mode}")
        self._mode: PickMode = mode
        self._start = start or str(Path.home())
        self._selected: str | None = None
        self._selected_label = Label("", id="selected-dir-label")

    def compose(self) -> ComposeResult:
        directory = self._mode == "directory"
        yield Header(icon="◆")
        self._path_input = Input(
            value=self._start,
            placeholder="Type or paste a folder" if directory else "Type or paste a path",
            id="path-input",
        )
        self._places = Select[str]([], prompt="Places", id="path-places", allow_blank=True)
        yield HorizontalGroup(
            self._path_input,
            Button("Go", id="go-button"),
            Button("Up", id="up-button"),
            self._places,
            id="path-bar",
        )
        tree = _Tree(self._start, folders_only=directory, id="path-directory-tree")
        card = Vertical(tree, id="path-tree-card", classes="card")
        if directory:
            card.border_title = "Choose destination folder"
            card.border_subtitle = "enter select · backspace up · prefer another disk"
        else:
            card.border_title = "Choose a disk image file"
            card.border_subtitle = "enter open · backspace up"
        yield card
        yield HorizontalGroup(
            Label("▸", id="selected-dir-icon"), self._selected_label, id="selected-dir-strip"
        )
        buttons = [Button("Cancel", id="cancel-button", variant="default")]
        if directory:
            buttons.append(
                Button("Use this folder", id="confirm-button", variant="primary", disabled=True)
            )
        yield Horizontal(*buttons, id="path-edit-button-container", classes="action-bar")
        yield Footer()

    async def on_mount(self) -> None:
        self._refresh_label()
        self.query_one(DirectoryTree).focus()
        if motion.enabled(self):
            motion.stagger_in(
                self.query(
                    "#path-bar, #path-tree-card, #selected-dir-strip, #path-edit-button-container"
                ).results(),
                step=0.07,
            )
        self.run_worker(self._load_places(), exclusive=True, group="places")

    async def _load_places(self) -> None:
        candidates = candidate_places(sys.platform, str(Path.home()), _user_name())
        folders = await asyncio.to_thread(_existing_folders, candidates)
        self._places.set_options((printable_label(folder), folder) for folder in folders)

    def _refresh_label(self) -> None:
        # Content.assemble never parses markup and the path is made printable.
        noun = "Selected folder: " if self._mode == "directory" else "Selected file: "
        shown = printable_label(self._selected) if self._selected else "none"
        self._selected_label.update(Content.assemble((noun, "dim"), (shown, "bold $primary")))

    def _select(self, path: str) -> None:
        self._selected = path
        self._refresh_label()
        if self._mode == "directory":
            self.query_one("#confirm-button", Button).disabled = False

    # ------------------------------------------------------------- navigation
    async def _navigate(self, path: str) -> None:
        """Show `path` in the tree (folder) or pick it (file mode)."""
        if not path:
            return
        if await asyncio.to_thread(os.path.isdir, path):
            self.query_one(DirectoryTree).path = path
            self._path_input.value = path
            if self._mode == "directory":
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
            self._path_input.value = str(event.path)

    def on_directory_tree_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        event.stop()
        if self._mode == "file":
            self.dismiss(str(event.path))

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "confirm-button" and self._selected is not None:
            self.dismiss(self._selected)
        elif event.button.id == "cancel-button":
            self.dismiss(None)
        elif event.button.id == "go-button":
            await self._navigate(self._path_input.value)
        elif event.button.id == "up-button":
            await self.action_up()

    def action_cancel(self) -> None:
        self.dismiss(None)


def _user_name() -> str | None:
    for variable in ("USER", "LOGNAME"):
        value = os.environ.get(variable)
        if value:
            return value
    return None
