"""Pick an image file to open or a destination folder (returns via dismiss)."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import ClassVar, Literal

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, HorizontalGroup, Vertical
from textual.content import Content
from textual.screen import Screen
from textual.widgets import Button, DirectoryTree, Footer, Header, Label

from recoverpy.ui import motion

PickMode = Literal["file", "directory"]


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
        Binding("c", "cancel", "Cancel"),
    ]

    def __init__(self, mode: PickMode, start: str | None = None) -> None:
        super().__init__(name=f"pick-{mode}")
        self._mode: PickMode = mode
        self._start = start or str(Path.home())
        self._selected: str | None = None
        self._selected_label = Label("", id="selected-dir-label")

    def compose(self) -> ComposeResult:
        yield Header(icon="◆")
        tree = _Tree(self._start, folders_only=self._mode == "directory", id="path-directory-tree")
        card = Vertical(tree, id="path-tree-card", classes="card")
        if self._mode == "directory":
            card.border_title = "Choose destination folder"
            card.border_subtitle = "space expand · enter select · confirm"
        else:
            card.border_title = "Choose a disk image file"
            card.border_subtitle = "space expand · enter open"
        yield card
        yield HorizontalGroup(
            Label("▸", id="selected-dir-icon"), self._selected_label, id="selected-dir-strip"
        )
        buttons = [Button("Cancel", id="cancel-button", variant="default")]
        if self._mode == "directory":
            buttons.append(
                Button("Confirm", id="confirm-button", variant="primary", disabled=True)
            )
        yield Horizontal(*buttons, id="path-edit-button-container", classes="action-bar")
        yield Footer()

    def on_mount(self) -> None:
        self._refresh_label()
        self.query_one(DirectoryTree).focus()
        if motion.enabled(self):
            motion.stagger_in(
                self.query(
                    "#path-tree-card, #selected-dir-strip, #path-edit-button-container"
                ).results(),
                step=0.07,
            )

    def _refresh_label(self) -> None:
        # Content.assemble never parses markup: the path is rendered verbatim.
        noun = "Selected folder: " if self._mode == "directory" else "Selected file: "
        self._selected_label.update(
            Content.assemble((noun, "dim"), (self._selected or "none", "bold $primary"))
        )

    def on_directory_tree_directory_selected(
        self, event: DirectoryTree.DirectorySelected
    ) -> None:
        event.stop()
        if self._mode == "directory":
            self._selected = str(event.path)
            self._refresh_label()
            self.query_one("#confirm-button", Button).disabled = False

    def on_directory_tree_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        event.stop()
        if self._mode == "file":
            self.dismiss(str(event.path))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "confirm-button" and self._selected is not None:
            self.dismiss(self._selected)
        elif event.button.id == "cancel-button":
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)
