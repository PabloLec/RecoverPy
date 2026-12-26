"""Save the selection into a new file of a folder chosen by the user."""

from __future__ import annotations

from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Label, RadioButton, RadioSet

from recoverpy.lib.application.models import ControllerSnapshot, SaveStart
from recoverpy.lib.export.models import ExportFormat, SaveKind, SaveOutcome
from recoverpy.lib.text.text_processing import printable_label
from recoverpy.log.logger import log
from recoverpy.ui.host import Host, host, sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal, MessageModal
from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.widgets.source_list import format_size
from recoverpy.ui.widgets.top_bar import TopBar


def describe_outcome(outcome: SaveOutcome) -> str:
    written = f"{outcome.written:,} of {outcome.expected:,} bytes"
    path = printable_label(outcome.path) if outcome.path else None
    if outcome.kind is SaveKind.SAVED:
        return path or ""
    reason = outcome.error.user_message if outcome.error else ""
    if outcome.kind is SaveKind.NOT_CREATED:
        return f"Nothing was saved. {reason} Your selection is kept.".strip()
    where = path or "a location that could not be confirmed"
    if outcome.kind is SaveKind.PARTIAL:
        return (
            f"The save stopped after {written}. The incomplete file was kept at {where}. "
            f"{reason} Your selection is kept."
        )
    return (
        f"All {outcome.expected:,} bytes were sent, but the save could not be confirmed "
        f"({where}). {reason} Your selection is kept."
    )


class SaveScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("e", "choose_folder", "Browse"),
        Binding("s", "save", "Save"),
        Binding("b,escape", "go_back", "Back", key_display="b"),
    ]

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._directory: str | None = None
        self._format = ExportFormat.TEXT
        self._seen_outcome: SaveOutcome | None = None
        self._saving = False
        self._contiguous = True

    @property
    def _app(self) -> Host:
        return host(self)

    def compose(self) -> ComposeResult:
        self._count_label = Label("", id="save-count", classes="title")
        self._folder_label = Label("", id="save-folder", markup=False)
        self._folder_label.border_title = "Folder"
        self._text_choice = RadioButton("Text", value=True, id="format-text")
        self._binary_choice = RadioButton("Exact bytes", id="format-binary")
        self._save_button = Button("Save", id="save-button", variant="primary", disabled=True)
        yield TopBar()
        with Vertical(classes="page"):
            yield self._count_label
            with Horizontal(classes="field-row"):
                yield self._folder_label
                yield Button("Browse", id="browse-folder-button")
            yield RadioSet(self._text_choice, self._binary_choice, id="save-format")
            yield self._save_button
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.query_one("#browse-folder-button", Button).focus()

    # ---------------------------------------------------------------- snapshot
    async def apply_snapshot(self, snapshot: ControllerSnapshot) -> None:
        summary = snapshot.selection
        if summary.count:
            noun = "block" if summary.count == 1 else "blocks"
            self._count_label.update(
                f"{summary.count:,} {noun}, {format_size(summary.total_bytes)}"
            )
        self._contiguous = summary.contiguous
        self._binary_choice.disabled = not summary.contiguous
        if not summary.contiguous and self._format is ExportFormat.BINARY:
            self._text_choice.value = True
        self._saving = snapshot.saving
        self._save_button.disabled = (
            self._saving or self._directory is None or summary.count == 0
        )
        self._save_button.label = "Saving" if self._saving else "Save"
        outcome = snapshot.save_outcome
        if outcome is not None and outcome is not self._seen_outcome:
            self._seen_outcome = outcome
            await self._show_outcome(outcome)
        sync_bindings(self, self._save_button.disabled)

    async def _show_outcome(self, outcome: SaveOutcome) -> None:
        log.info("save - Outcome: %s", outcome.kind.name)
        if outcome.confirmation is not None:
            # Nothing was created: ask for this exact destination evidence.
            self._ask_consent(outcome.confirmation)
            return
        message = describe_outcome(outcome)
        if outcome.kind is SaveKind.SAVED:
            self.dismiss()
            await self.app.push_screen(MessageModal("save-modal", "Saved", message, "success"))
        else:
            await self.app.push_screen(
                MessageModal("save-error-modal", "Not saved", message, "error")
            )

    # ----------------------------------------------------------------- actions
    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        binary = event.pressed.id == "format-binary"
        self._format = ExportFormat.BINARY if binary else ExportFormat.TEXT

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        actions = {
            "browse-folder-button": self.action_choose_folder,
            "save-button": self.action_save,
        }
        action = actions.get(event.button.id or "")
        if action is not None:
            event.stop()
            await action()

    async def action_choose_folder(self) -> None:
        def chosen(path: str | None) -> None:
            if path is not None:
                self._directory = path
                self._folder_label.update(printable_label(path))
                self._save_button.disabled = self._saving
                self.set_focus(self._save_button)
                sync_bindings(self, self._save_button.disabled)

        self.app.push_screen(PathPickerScreen("directory", self._directory), chosen)

    async def action_save(self) -> None:
        if self._directory is None or self._saving:
            return
        self._start_save(consent=None)

    def _start_save(self, *, consent: str | None) -> None:
        directory = self._directory
        if directory is None:
            return
        result = self._app.controller.save_selection(directory, self._format, consent=consent)
        if result is SaveStart.STARTED:
            self._saving = True
            self._save_button.disabled = True
            self._save_button.label = "Saving"
        else:
            self.notify(result.value.capitalize() + ".", severity="warning")

    def _ask_consent(self, digest: str) -> None:
        def answered(answer: bool | None) -> None:
            if answer:
                self._start_save(consent=digest)

        self.app.push_screen(
            ConfirmModal(
                "Save in this folder?",
                "It may be on the disk being recovered: saving there can overwrite the "
                "data you are looking for. Prefer another disk.",
                "Save anyway",
            ),
            answered,
        )

    async def action_go_back(self) -> None:
        self.dismiss()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "save" and self._save_button.disabled:
            return None
        return True
