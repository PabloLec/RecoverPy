"""Screen used to confirm save."""

from __future__ import annotations

from typing import ClassVar, cast

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Center, Horizontal, HorizontalGroup, Middle, Vertical
from textual.message import Message
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Label

from recoverpy.lib.saver import Saver
from recoverpy.log.logger import log
from recoverpy.ui import motion
from recoverpy.ui.screens.modal import slide_up
from recoverpy.ui.screens.screen_path_edit import PathEditScreen


class SaveScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("e", "edit_save_path", "Edit path"),
        Binding("s", "save", "Save"),
        Binding("b", "go_back", "Go back"),
    ]

    class Saved(Message):
        def __init__(self, save_path: str) -> None:
            super().__init__()
            self.save_path = save_path

    def __init__(self, *args, **kwargs) -> None:  # type: ignore
        super().__init__(*args, **kwargs)
        self._saver: Saver | None = None
        self._animate_entrance = False
        # Paths are untrusted text: never interpret them as markup.
        self._save_path_label = Label("", id="save-path-label", markup=False)
        self._save_count_label = Label(
            "No block selected", id="save-count-label", classes="badge -primary"
        )
        self._edit_save_path_button = Button(
            "Edit save path", id="edit-save-path-button", variant="primary"
        )
        self._save_card = Vertical(id="save-card", classes="card")
        self._save_card.border_title = "Save recovered data"

    def compose(self) -> ComposeResult:
        yield Header(icon="◆")
        with Middle(id="save-middle"), Center(), self._save_card:
            yield HorizontalGroup(
                Label("▤", id="save-count-icon"),
                self._save_count_label,
                id="save-count-row",
            )
            yield Label(
                "Current save path:", id="save-path-title-label", classes="muted"
            )
            yield HorizontalGroup(
                Label("▸", id="save-path-icon"),
                self._save_path_label,
                id="save-path-container",
            )
            yield Label(
                "Blocks are written in order to a new "
                "recoverpy-save-<timestamp> file in this folder.",
                id="save-hint",
                classes="hint",
                markup=False,
            )
            yield Horizontal(
                Button("Go back", id="go-back-button", variant="default"),
                self._edit_save_path_button,
                Button("Save", id="save-button", variant="success"),
                id="action-buttons-container",
                classes="action-bar",
            )
        yield Footer()
        log.debug("save - Save screen composed")

    def on_mount(self) -> None:
        self.set_focus(self._edit_save_path_button)

    def on_screen_resume(self) -> None:
        # Only animate when arriving from the result screen, not when coming
        # back from the path picker.
        animate, self._animate_entrance = self._animate_entrance, False
        if not animate or not motion.enabled(self):
            return
        # Card glides up and fades in, then its rows cascade in.
        slide_up(self._save_card, rows=2, duration=motion.BASE)
        motion.fade_in(self._save_card, duration=motion.FAST)
        motion.stagger_in(self._save_card.children, delay=0.08, step=0.05)

    def set_saver(self, saver: Saver) -> None:
        self._saver = saver
        self._animate_entrance = True
        self._update_save_path_label()
        self._update_save_count_label()

    def _update_save_count_label(self) -> None:
        count = self._saver.get_blocks_to_save_count() if self._saver else 0
        if count:
            text = f"{count} block{'s' if count > 1 else ''} selected"
        else:
            text = "No block selected"
        self._save_count_label.update(text)
        self._save_count_label.set_class(bool(count), "-success")
        self._save_count_label.set_class(not count, "-primary")

    def _update_save_path_label(self) -> None:
        if self._saver:
            self._save_path_label.update(str(self._saver.save_path))
            log.info(f"save - Save path set to {self._saver.save_path}")
        else:
            log.error("save - Saver not set for path setting")

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        actions = {
            "go-back-button": self._handle_go_back,
            "edit-save-path-button": self._handle_edit_save_path,
            "save-button": self._handle_save,
        }

        button_id = event.button.id
        if button_id in actions:
            await actions[button_id]()

    async def _handle_go_back(self) -> None:
        log.info("save - Go back button pressed")
        self.app.pop_screen()

    async def _handle_edit_save_path(self) -> None:
        log.info("save - Edit save path button pressed")
        if self._saver:
            cast(PathEditScreen, self.app.get_screen("path_edit")).set_selected_dir(
                str(self._saver.save_path)
            )
        await self.app.push_screen("path_edit")

    async def _handle_save(self) -> None:
        if self._saver:
            log.info("save - Save button pressed")
            self._saver.save_results()
            self.app.pop_screen()
            if self._saver.last_saved_file:
                self.app.post_message(
                    self.Saved(str(self._saver.save_path / self._saver.last_saved_file))
                )
        else:
            log.error("save - Saver not set for saving")
            self.notify("Nothing to save yet.", severity="warning")

    async def on_path_edit_screen_confirm(self, event: PathEditScreen.Confirm) -> None:
        if self._saver:
            self._saver.set_save_path(event.selected_dir)
            self._update_save_path_label()
        else:
            log.error("save - Saver not set for path editing")
            self.notify("Saver is not initialized.", severity="error")

    async def action_go_back(self) -> None:
        await self._handle_go_back()

    async def action_edit_save_path(self) -> None:
        await self._handle_edit_save_path()

    async def action_save(self) -> None:
        await self._handle_save()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "save" and self._saver is None:
            return None
        return True
