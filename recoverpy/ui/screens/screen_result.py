"""Block viewer: browse display blocks around a hit and add them to the selection."""

from __future__ import annotations

from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, HorizontalGroup, Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Label, RichLog

from recoverpy.lib.application.models import ControllerSnapshot, Preview, SourcePhase
from recoverpy.lib.export.models import AddResult
from recoverpy.lib.search.models import Hit
from recoverpy.lib.storage.models import HealthState
from recoverpy.lib.text.text_processing import (
    printable_block,
    printable_label,
    printable_ratio,
)
from recoverpy.ui import motion
from recoverpy.ui.host import Host, host, sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal

_GAUGE_CELLS = 8


def _block_count_text(count: int) -> str:
    return f"{count} block{'s' if count != 1 else ''} selected"


class ResultScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        # Priority: the focusable RichLog would otherwise swallow left/right.
        Binding("left", "previous", "Previous", priority=True),
        Binding("right", "next", "Next", priority=True),
        Binding("a", "add_block", "Add / remove block"),
        Binding("s", "save", "Save"),
        Binding("b", "go_back", "Go back"),
    ]

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._block_index = 0
        self._block_count = 0
        self._block_size = 0
        self._hit: Hit | None = None
        self._preview: Preview | None = None
        self._ticket: int | None = None
        self._source_label = ""

    @property
    def _app(self) -> Host:
        return host(self)

    def compose(self) -> ComposeResult:
        self._block_label = Label("", id="inode-label")
        self._meta_label = Label("", id="result-meta", classes="muted", markup=False)
        self._count_label = Label(_block_count_text(0), id="block-count", classes="badge -primary")
        self._gauge = Label("", id="text-gauge")
        self._gauge.tooltip = "Share of printable text in this block"
        # Recovered data is untrusted: markup stays disabled.
        self._content = RichLog(markup=False, wrap=True, id="block-content")
        self._card = Vertical(self._content, id="block-card", classes="card")
        self._card.border_title = "Block content"
        self._previous_button = Button("◀ Previous", id="previous-button")
        self._add_button = Button("+ Add block", id="add-block-button", variant="primary")
        self._next_button = Button("Next ▶", id="next-button")
        self._save_button = Button("Save", id="save-button", disabled=True, variant="success")
        yield Header(icon="◆")
        yield HorizontalGroup(
            self._block_label,
            self._meta_label,
            Label("", id="result-info-spacer"),
            self._gauge,
            self._count_label,
            id="result-info",
        )
        yield self._card
        yield Horizontal(
            HorizontalGroup(Button("Go back", id="go-back-button"), id="result-actions-left"),
            HorizontalGroup(
                self._previous_button,
                self._add_button,
                self._next_button,
                id="block-buttons-container",
            ),
            HorizontalGroup(self._save_button, id="result-actions-right"),
            id="result-actions",
            classes="action-bar",
        )
        yield Footer()

    def open_hit(self, hit: Hit, source_label: str) -> None:
        self._hit = hit
        self._source_label = source_label
        self._navigate(hit.block_index)
        if self.is_mounted and motion.enabled(self):
            motion.stagger_in(
                self.query("#result-info, #block-card, #result-actions").results(),
                step=0.07,
                duration=motion.BASE,
            )

    def _navigate(self, block_index: int) -> None:
        controller = self._app.controller
        hit = self._hit if self._hit and self._hit.block_index == block_index else None
        self._block_index = block_index
        self._preview = None
        self._ticket = controller.request_preview(block_index, hit)
        self._content.clear()
        self._content.loading = self._ticket is not None
        self._gauge.update("")
        self._block_label.update(f"Block {block_index}")
        self._refresh_actions()

    # ---------------------------------------------------------------- snapshot
    async def apply_snapshot(self, snapshot: ControllerSnapshot) -> None:
        if snapshot.source is not None:
            self._block_count = snapshot.source.block_count()
            self._block_size = snapshot.source.display_block_size
            self._meta_label.update(
                f"{printable_label(self._source_label)} · {self._block_size:,} B blocks"
            )
        self._count_label.update(_block_count_text(snapshot.selection.count))
        self._count_label.set_class(snapshot.selection.count > 0, "-success")
        self._count_label.set_class(snapshot.selection.count == 0, "-primary")
        self._save_button.disabled = snapshot.selection.count == 0
        invalid = snapshot.health is not None and snapshot.health is not HealthState.VALID
        if invalid or snapshot.phase is not SourcePhase.OPEN:
            if self._ticket is not None or self._preview is not None:
                self._ticket = None
                self._preview = None
                self._show_error("The source changed or was closed: blocks can no longer be read.")
        elif snapshot.preview_error is not None and self._ticket is not None:
            self._ticket = None
            self._show_error(snapshot.preview_error.user_message)
        preview = snapshot.preview
        if preview is not None and preview.ticket == self._ticket and self._preview is not preview:
            self._show_preview(preview)
        self._refresh_actions()

    def _show_preview(self, preview: Preview) -> None:
        self._preview = preview
        self._content.loading = False
        self._content.clear()
        self._content.write(printable_block(preview.data, preview.form, preview.offset))
        self._card.remove_class("-error")
        ratio = printable_ratio(preview.data, preview.form, preview.offset)
        filled = round(ratio * _GAUGE_CELLS)
        for level in ("-high", "-mid", "-low"):
            self._gauge.remove_class(level)
        self._gauge.update(f"{'▰' * filled}{'▱' * (_GAUGE_CELLS - filled)} {ratio:4.0%} text")
        self._gauge.add_class("-high" if ratio >= 0.8 else "-mid" if ratio >= 0.4 else "-low")
        subtitle = (
            f"block {preview.block_index} · offset {preview.offset:,} (0x{preview.offset:x})"
            f" · {len(preview.data):,} bytes"
        )
        hit = self._hit
        if hit is not None and hit.block_index == preview.block_index:
            subtitle = f"match at offset {hit.offset:,} (0x{hit.offset:x}) · " + subtitle
        if preview.changed_since_scan:
            subtitle = "⚠ differs from what the scan read · " + subtitle
        self._card.border_subtitle = subtitle
        if self._app.controller.preview_is_selected():
            self._card.add_class("-selected")
            self._card.border_subtitle = "✓ in selection · " + subtitle
        else:
            self._card.remove_class("-selected")
        if motion.enabled(self):
            motion.fade_in(self._content, duration=motion.FAST)

    def _show_error(self, message: str) -> None:
        self._content.loading = False
        self._content.clear()
        self._content.write(message)
        self._card.add_class("-error")
        self._card.border_subtitle = f"✖ unreadable · block {self._block_index}"

    def _refresh_actions(self) -> None:
        self._previous_button.disabled = self._block_index <= 0
        self._next_button.disabled = self._block_index + 1 >= self._block_count > 0
        self._add_button.disabled = self._preview is None
        selected = self._preview is not None and self._app.controller.preview_is_selected()
        self._add_button.label = "− Remove block" if selected else "+ Add block"
        if self.is_mounted:
            focused = self.focused
            if focused is None or focused.disabled:
                self.set_focus(self._next_button if self._add_button.disabled else self._add_button)
            sync_bindings(
                self,
                self._previous_button.disabled,
                self._next_button.disabled,
                self._add_button.disabled,
                self._save_button.disabled,
            )

    # ----------------------------------------------------------------- actions
    async def on_button_pressed(self, event: Button.Pressed) -> None:
        actions = {
            "go-back-button": self.action_go_back,
            "previous-button": self.action_previous,
            "add-block-button": self.action_add_block,
            "next-button": self.action_next,
            "save-button": self.action_save,
        }
        action = actions.get(event.button.id or "")
        if action is not None:
            event.stop()
            await action()

    async def action_previous(self) -> None:
        if self._block_index > 0:
            self._navigate(self._block_index - 1)

    async def action_next(self) -> None:
        if self._block_index + 1 < self._block_count:
            self._navigate(self._block_index + 1)

    async def action_add_block(self) -> None:
        """Add the block shown, or remove it when it is already selected."""
        if self._preview is None:
            return
        controller = self._app.controller
        if controller.preview_is_selected():
            if controller.remove_preview_from_selection():
                self._card.remove_class("-selected")
                self.notify(f"Block {self._block_index} removed from selection", timeout=2.5)
            else:
                self.notify("The selection cannot change while saving.", severity="warning")
            self._refresh_actions()
            return
        result = controller.add_preview_to_selection()
        if result is AddResult.CONFLICT:
            self._confirm_replace()
        elif result is AddResult.OTHER_SOURCE:
            self._confirm_new_selection()
        elif result is AddResult.ADDED:
            self._added()
        elif result is not AddResult.ALREADY_SELECTED:
            self.notify(result.value.capitalize() + ".", severity="warning")
        self._refresh_actions()

    def _added(self) -> None:
        self._card.add_class("-selected")
        if motion.enabled(self):
            motion.flash(self._count_label, self.app.current_theme.success or "green")
        self.notify(
            f"Block {self._block_index} added to selection",
            title="✓ Added",
            timeout=2.5,
            markup=False,
        )

    def _confirm_replace(self) -> None:
        def answered(confirmed: bool | None) -> None:
            if confirmed:
                self._app.controller.add_preview_to_selection(replace=True)
                self.notify(f"Block {self._block_index} replaced in the selection")
                self._refresh_actions()

        self.app.push_screen(
            ConfirmModal(
                "Replace the selected block?",
                "This block was already added with different bytes. "
                "Replace the previous copy with what is shown now?",
                "Replace",
            ),
            answered,
        )

    def _confirm_new_selection(self) -> None:
        count = self._app.controller.selection.summary().count
        noun = "block" if count == 1 else "blocks"

        def answered(confirmed: bool | None) -> None:
            controller = self._app.controller
            if confirmed and controller.discard_selection():
                if controller.add_preview_to_selection() is AddResult.ADDED:
                    self._added()
                self._refresh_actions()

        self.app.push_screen(
            ConfirmModal(
                "Start a new selection?",
                f"The selection holds {count} {noun} of a previous search that were not "
                "saved. Blocks of different searches are never mixed. Discard them and "
                "add this block?",
                "Discard and add",
            ),
            answered,
        )

    async def action_save(self) -> None:
        if self._app.controller.selection.summary().count:
            await self._app.open_save()

    async def action_go_back(self) -> None:
        self.dismiss()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "previous" and self._block_index <= 0:
            return None
        if action == "next" and self._block_index + 1 >= self._block_count > 0:
            return None
        if action == "save" and self._save_button.disabled:
            return None
        if action == "add_block" and self._preview is None:
            return None
        return True
