"""Screen used to select result save path."""

from __future__ import annotations

from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, HorizontalGroup, Vertical
from textual.content import Content
from textual.message import Message
from textual.screen import Screen
from textual.widgets import Button, DirectoryTree, Footer, Header, Label

from recoverpy.log.logger import log
from recoverpy.ui import motion
from recoverpy.ui.widgets.folder_only_directory_tree import FolderOnlyDirectoryTree


class PathEditScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "confirm", "Confirm path", priority=True),
        Binding("escape", "cancel", "Cancel", priority=True),
        Binding("c", "cancel", "Cancel"),
    ]

    def __init__(self, *args, **kwargs) -> None:  # type: ignore
        super().__init__(*args, **kwargs)
        self._selected_dir = "/"
        self._directory_tree: DirectoryTree | None = None
        self._selected_dir_label = Label("", id="selected-dir-label")

    class Confirm(Message):
        def __init__(self, selected_dir: str) -> None:
            super().__init__()
            self.selected_dir = selected_dir

    def compose(self) -> ComposeResult:
        yield Header(icon="◆")
        self._directory_tree = FolderOnlyDirectoryTree("/", id="path-directory-tree")
        tree_card = Vertical(self._directory_tree, id="path-tree-card", classes="card")
        tree_card.border_title = "Choose destination folder"
        tree_card.border_subtitle = "space expand · click select · enter confirm"
        yield tree_card
        yield HorizontalGroup(
            Label("▸", id="selected-dir-icon"),
            self._selected_dir_label,
            id="selected-dir-strip",
        )
        yield Horizontal(
            Button("Cancel", id="cancel-button", variant="default"),
            Button("Confirm", id="confirm-button", variant="primary"),
            id="path-edit-button-container",
            classes="action-bar",
        )
        yield Footer()
        log.info("path_edit - Path edit screen composed")

    def on_mount(self) -> None:
        self._update_selected_dir_label()
        if self._directory_tree:
            self._directory_tree.focus()

    def on_screen_resume(self) -> None:
        if self.is_mounted and motion.enabled(self):
            motion.stagger_in(
                self.query(
                    "#path-tree-card, #selected-dir-strip, #path-edit-button-container"
                ).results(),
                step=0.07,
            )

    def set_selected_dir(self, directory: str) -> None:
        self._selected_dir = directory
        self._update_selected_dir_label()

    def _update_selected_dir_label(self) -> None:
        # Content.assemble never parses markup: the path is rendered verbatim.
        self._selected_dir_label.update(
            Content.assemble(
                ("Selected directory: ", "dim"),
                (self._selected_dir, "bold $primary"),
            )
        )

    async def on_directory_tree_directory_selected(
        self, event: DirectoryTree.DirectorySelected
    ) -> None:
        event.stop()
        self._selected_dir = str(event.path)
        self._update_selected_dir_label()
        if self.is_mounted:
            # Acknowledge the new choice: the path fades in.
            motion.fade_in(self._selected_dir_label, duration=motion.FAST)

    async def on_directory_tree_file_selected(
        self, event: DirectoryTree.FileSelected
    ) -> None:
        event.stop()
        self.notify("Only directories can be selected.", severity="warning")

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id not in {"confirm-button", "cancel-button"}:
            return
        event.stop()
        if event.button.id == "confirm-button":
            await self.action_confirm()
        else:
            self.action_cancel()

    async def action_confirm(self) -> None:
        log.info("path_edit - Confirm button pressed")
        self.app.get_screen("save").post_message(self.Confirm(self._selected_dir))
        self.app.pop_screen()

    def action_cancel(self) -> None:
        self.app.pop_screen()
