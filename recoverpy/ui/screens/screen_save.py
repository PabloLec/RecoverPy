"""Save the selection into a new file of a folder chosen by the user."""

from __future__ import annotations

from typing import Any, ClassVar

from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.widgets import Button, Label, RadioButton, RadioSet

from recoverpy.lib.application.models import ControllerSnapshot, SaveStart
from recoverpy.lib.export.models import ExportFormat, SaveKind, SaveOutcome
from recoverpy.lib.text.text_processing import printable_label
from recoverpy.log.logger import log
from recoverpy.ui.formatting import format_size, plural
from recoverpy.ui.host import sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal, MessageModal
from recoverpy.ui.screens.page import PageScreen
from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.widgets.actions import Action, ActionBar
from recoverpy.ui.widgets.rounded import Card, RoundLabel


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


class SaveScreen(PageScreen[None]):
    LAYOUT = "-form"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("e", "choose_folder", "Browse"),
        Binding("s", "save", "Save"),
        Binding("b,escape", "go_back", "Back", key_display="b"),
    ]
    ACTIONS = (
        Action("go_back", "Back", "b", back=True),
        Action("save", "Save", "s", "primary"),
    )

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._directory: str | None = None
        self._format = ExportFormat.TEXT
        self._seen_outcome: SaveOutcome | None = None
        self._saving = False
        self._has_blocks = False
        self._contiguous = True

    def compose_body(self) -> ComposeResult:
        self._folder = RoundLabel("No folder", id="save-folder", classes="-empty", markup=False)
        self._text_choice = RadioButton("Text", value=True, id="format-text")
        self._binary_choice = RadioButton("Exact bytes", id="format-binary")
        self._card = Card(title="Save", id="save-card", classes="-form")
        with self._card:
            with Horizontal(classes="form-row"):
                yield Label("Folder", classes="form-label")
                yield self._folder
                yield ActionBar(Action("choose_folder", "Browse", "e"))
            with Horizontal(classes="form-row"):
                yield Label("Format", classes="form-label")
                yield RadioSet(self._text_choice, self._binary_choice, id="save-format")

    def on_mount(self) -> None:
        self.query_one("#choose-folder-button", Button).focus()

    # ---------------------------------------------------------------- snapshot
    async def apply_snapshot(self, snapshot: ControllerSnapshot) -> None:
        summary = snapshot.selection
        if summary.count:
            self._card.note = f"{plural(summary.count, 'block')}, {format_size(summary.total_bytes)}"
        self._contiguous = summary.contiguous
        self._binary_choice.disabled = not summary.contiguous
        if not summary.contiguous and self._format is ExportFormat.BINARY:
            self._text_choice.value = True
        self._saving = snapshot.saving
        self._has_blocks = summary.count > 0
        outcome = snapshot.save_outcome
        if outcome is not None and outcome is not self._seen_outcome:
            self._seen_outcome = outcome
            await self._show_outcome(outcome)
        sync_bindings(self, self._can_save())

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

    def _can_save(self) -> bool:
        return self._has_blocks and self._directory is not None and not self._saving

    @on(events.Click, "#save-folder")
    async def action_choose_folder(self) -> None:
        def chosen(path: str | None) -> None:
            if path is not None:
                self._directory = path
                self._folder.update(printable_label(path))
                self._folder.remove_class("-empty")
                sync_bindings(self, self._can_save())
                self.call_after_refresh(self._focus_save)

        self.app.push_screen(PathPickerScreen("directory", self._directory), chosen)

    def _focus_save(self) -> None:
        self.query_one("#save-button", Button).focus()

    async def action_save(self) -> None:
        if self._can_save():
            self._start_save(consent=None)

    def _start_save(self, *, consent: str | None) -> None:
        directory = self._directory
        if directory is None:
            return
        result = self._app.controller.save_selection(directory, self._format, consent=consent)
        if result is SaveStart.STARTED:
            self._saving = True
            sync_bindings(self, self._can_save())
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
        if action == "save" and not self._can_save():
            return None
        return True
