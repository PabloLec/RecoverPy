"""Save the selection into a new file of a folder chosen by the user."""

from __future__ import annotations

from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Center, Horizontal, HorizontalGroup, Middle, Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Label, RadioButton, RadioSet

from recoverpy.lib.application.models import ControllerSnapshot, SaveStart
from recoverpy.lib.export.models import ExportFormat, SaveKind, SaveOutcome
from recoverpy.lib.text.text_processing import printable_label
from recoverpy.log.logger import log
from recoverpy.ui import motion
from recoverpy.ui.host import Host, host, sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal, install_and_push_modal, slide_up
from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.widgets.source_list import format_size

_TEXT_HINT = (
    "Text: blocks decoded as UTF-8 (invalid bytes dropped) and joined by line "
    "breaks. It is an interpretation, not an exact copy."
)
_BINARY_HINT = "Binary: the exact bytes of the selected blocks, which must be contiguous."


def describe_outcome(outcome: SaveOutcome) -> str:
    written = f"{outcome.written:,} of {outcome.expected:,} bytes"
    path = printable_label(outcome.path) if outcome.path else None
    if outcome.kind is SaveKind.SAVED:
        return f"Saved results to {path}"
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
        Binding("e", "choose_folder", "Choose folder"),
        Binding("s", "save", "Save"),
        Binding("b", "go_back", "Go back"),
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
        self._count_label = Label("No block selected", id="save-count-label", classes="badge -primary")
        self._path_label = Label("No folder chosen", id="save-path-label", markup=False)
        self._text_choice = RadioButton("Text", value=True, id="format-text")
        self._binary_choice = RadioButton("Binary (exact bytes)", id="format-binary")
        self._format_set = RadioSet(self._text_choice, self._binary_choice, id="save-format")
        self._hint = Label(_TEXT_HINT, id="save-hint", classes="hint", markup=False)
        self._save_button = Button("Save", id="save-button", variant="success", disabled=True)
        self._card = Vertical(id="save-card", classes="card")
        self._card.border_title = "Save recovered data"
        yield Header(icon="◆")
        with Middle(id="save-middle"), Center(), self._card:
            yield HorizontalGroup(
                Label("▤", id="save-count-icon"), self._count_label, id="save-count-row"
            )
            yield Label("Destination folder:", id="save-path-title-label", classes="muted")
            yield HorizontalGroup(
                Label("▸", id="save-path-icon"), self._path_label, id="save-path-container"
            )
            yield self._format_set
            yield self._hint
            yield Horizontal(
                Button("Go back", id="go-back-button"),
                Button("Choose folder", id="edit-save-path-button", variant="primary"),
                self._save_button,
                id="action-buttons-container",
                classes="action-bar",
            )
        yield Footer()

    def on_mount(self) -> None:
        self.set_focus(self.query_one("#edit-save-path-button", Button))
        if motion.enabled(self):
            slide_up(self._card, rows=2, duration=motion.BASE)
            motion.fade_in(self._card, duration=motion.FAST)

    # ---------------------------------------------------------------- snapshot
    async def apply_snapshot(self, snapshot: ControllerSnapshot) -> None:
        summary = snapshot.selection
        if summary.count:
            noun = "block" if summary.count == 1 else "blocks"
            self._count_label.update(
                f"{summary.count} {noun} selected · {format_size(summary.total_bytes)}"
            )
        else:
            self._count_label.update("No block selected")
        self._count_label.set_class(summary.count > 0, "-success")
        self._count_label.set_class(summary.count == 0, "-primary")
        self._contiguous = summary.contiguous
        self._binary_choice.disabled = not summary.contiguous
        if not summary.contiguous and self._format is ExportFormat.BINARY:
            self._text_choice.value = True
        self._saving = snapshot.saving
        self._save_button.disabled = (
            self._saving or self._directory is None or summary.count == 0
        )
        self._save_button.label = "Saving…" if self._saving else "Save"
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
            await install_and_push_modal(self.app, "save-modal", message)
        else:
            await install_and_push_modal(self.app, "save-error-modal", message)

    # ----------------------------------------------------------------- actions
    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        binary = event.pressed.id == "format-binary"
        self._format = ExportFormat.BINARY if binary else ExportFormat.TEXT
        self._hint.update(_BINARY_HINT if binary else _TEXT_HINT)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        actions = {
            "go-back-button": self.action_go_back,
            "edit-save-path-button": self.action_choose_folder,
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
                self._path_label.update(printable_label(path))
                self._save_button.disabled = self._saving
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
            self._save_button.label = "Saving…"
        else:
            self.notify(result.value.capitalize() + ".", severity="warning")

    def _ask_consent(self, digest: str) -> None:
        def answered(answer: bool | None) -> None:
            if answer:
                self._start_save(consent=digest)

        self.app.push_screen(
            ConfirmModal(
                "Save on this folder?",
                "RecoverPy cannot prove that this folder is on another disk than the "
                "device being recovered. Writing there may overwrite the data you are "
                "trying to recover. Prefer a folder on a different disk (USB drive...).",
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
