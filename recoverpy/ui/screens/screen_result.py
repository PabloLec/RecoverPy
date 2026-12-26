"""Block viewer: browse the blocks around a result and select those to save."""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.geometry import Offset
from textual.screen import Screen
from textual.widgets import Label, RichLog

from recoverpy.lib.application.models import ControllerSnapshot, Preview, SourcePhase
from recoverpy.lib.export.models import AddResult
from recoverpy.lib.search.models import Hit
from recoverpy.lib.storage.models import HealthState
from recoverpy.lib.text.text_processing import printable_block
from recoverpy.ui import motion
from recoverpy.ui.host import Host, host, sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.widgets.actions import Action, ActionBar, Keys
from recoverpy.ui.widgets.rounded import Card
from recoverpy.ui.widgets.top_bar import TopBar

_UNPRINTABLE = r"·+"


class ResultScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        # Priority: the focusable RichLog would otherwise swallow left/right.
        Binding("left", "previous", "Previous", priority=True),
        Binding("right", "next", "Next", priority=True),
        Binding("a", "select_block", "Select"),
        Binding("a", "unselect_block", "Unselect"),
        Binding("s", "save", "Save"),
        Binding("b,escape", "go_back", "Results", key_display="b"),
    ]

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._block_index = 0
        self._block_count = 0
        self._hit: Hit | None = None
        self._preview: Preview | None = None
        self._ticket: int | None = None
        self._shown_index: int | None = None
        self._selected_count = 0
        self._offset = ""

    @property
    def _app(self) -> Host:
        return host(self)

    def compose(self) -> ComposeResult:
        # Recovered data is untrusted: markup stays disabled.
        self._content = RichLog(markup=False, wrap=True, id="block-content")
        self._card = Card(self._content, title="Block", id="block-card")
        self._changed = Label("Changed since the search", id="block-changed")
        yield TopBar()
        with Vertical(classes="page"):
            yield self._changed
            yield self._card
        yield ActionBar(
            Action("previous", "Previous", "←"),
            Action("next", "Next", "→"),
            Action("select_block", "Select", "a", "primary"),
            Action("unselect_block", "Unselect", "a"),
            Action("save", "Save", "s", "primary"),
            Action("go_back", "Results", "b"),
        )
        yield Keys()

    def on_mount(self) -> None:
        self._changed.display = False
        self.set_focus(self._content)
        motion.rise_in([self._card])

    def open_hit(self, hit: Hit) -> None:
        self._hit = hit
        self._navigate(hit.block_index)

    def _navigate(self, block_index: int) -> None:
        hit = self._hit if self._hit and self._hit.block_index == block_index else None
        self._block_index = block_index
        self._preview = None
        self._ticket = self._app.controller.request_preview(block_index, hit)
        self._card.title = f"Block {block_index}"
        self._card.note = ""
        self._refresh_actions()

    # ---------------------------------------------------------------- snapshot
    async def apply_snapshot(self, snapshot: ControllerSnapshot) -> None:
        if snapshot.source is not None:
            self._block_count = snapshot.source.block_count()
        self._selected_count = snapshot.selection.count
        invalid = snapshot.health is not None and snapshot.health is not HealthState.VALID
        if invalid or snapshot.phase is not SourcePhase.OPEN:
            if self._ticket is not None or self._preview is not None:
                self._show_error("The source changed or was closed: blocks can no longer be read.")
        elif snapshot.preview_error is not None and self._ticket is not None:
            self._show_error(snapshot.preview_error.user_message)
        preview = snapshot.preview
        if preview is not None and preview.ticket == self._ticket and self._preview is not preview:
            self._show_preview(preview)
        self._refresh_actions()

    def _show_preview(self, preview: Preview) -> None:
        self._preview = preview
        self._content.clear()
        self._content.write(self._styled(printable_block(preview.data, preview.form, preview.offset)))
        self._card.remove_class("-error")
        self._offset = f"offset {preview.offset:,} (0x{preview.offset:x})"
        self._changed.display = preview.changed_since_scan
        # The next block comes from the right, the previous one from the left.
        step = preview.block_index - self._shown_index if self._shown_index is not None else 0
        self._shown_index = preview.block_index
        side = 6 if step > 0 else -6 if step < 0 else 0
        motion.slide_in(self._content, Offset(side, 0), duration=motion.BASE)

    def _styled(self, block: str) -> Text:
        """The searched text stands out, what is not text fades."""
        colors = self.app.theme_variables
        text = Text(block)
        text.highlight_regex(_UNPRINTABLE, colors["border"])
        if self._app.searched_line:
            found = f"bold {colors['on-mark']} on {colors['primary']}"
            text.highlight_words([self._app.searched_line], found)
        return text

    def _show_error(self, message: str) -> None:
        self._ticket = None
        self._preview = None
        self._content.clear()
        self._content.write(message)
        self._card.add_class("-error")
        self._offset = ""
        self._changed.display = False

    def _is_selected(self) -> bool:
        return self._preview is not None and self._app.controller.preview_is_selected()

    def _refresh_actions(self) -> None:
        selected = self._is_selected()
        if selected and not self._card.has_class("-selected"):
            self._card.acknowledge()
        self._card.set_class(selected, "-selected")
        count = f"{self._selected_count:,} selected" if self._selected_count else ""
        self._card.note = "   ".join(part for part in (count, self._offset) if part)
        sync_bindings(
            self,
            self._block_index,
            self._block_count,
            self._preview is None,
            selected,
            self._selected_count > 0,
        )

    # ----------------------------------------------------------------- actions
    def action_previous(self) -> None:
        self._navigate(self._block_index - 1)

    def action_next(self) -> None:
        self._navigate(self._block_index + 1)

    def action_unselect_block(self) -> None:
        if not self._app.controller.remove_preview_from_selection():
            self.notify("The selection cannot change while saving.", severity="warning")
        self._refresh_actions()

    def action_select_block(self) -> None:
        result = self._app.controller.add_preview_to_selection()
        if result is AddResult.CONFLICT:
            self._confirm_replace()
        elif result is AddResult.OTHER_SOURCE:
            self._confirm_new_selection()
        elif result not in (AddResult.ADDED, AddResult.ALREADY_SELECTED):
            self.notify(result.value.capitalize() + ".", severity="warning")
        self._refresh_actions()

    def _confirm_replace(self) -> None:
        def answered(confirmed: bool | None) -> None:
            if confirmed:
                self._app.controller.add_preview_to_selection(replace=True)
                self._refresh_actions()

        self.app.push_screen(
            ConfirmModal(
                "Replace the selected block?",
                "This block was selected with other bytes than those shown now.",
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
                controller.add_preview_to_selection()
                self._refresh_actions()

        self.app.push_screen(
            ConfirmModal(
                "Start a new selection?",
                f"{count} {noun} of a previous search will be discarded without being saved.",
                "Discard",
            ),
            answered,
        )

    async def action_save(self) -> None:
        await self._app.open_save()

    def action_go_back(self) -> None:
        self.dismiss()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # None greys an action out; False hides what does not apply now.
        enabled: bool | None = True
        if action == "previous":
            enabled = self._block_index > 0
        elif action == "next":
            enabled = not self._block_index + 1 >= self._block_count > 0
        elif action == "save":
            enabled = self._selected_count > 0
        elif action == "select_block":
            if self._is_selected():
                return False
            enabled = self._preview is not None
        elif action == "unselect_block":
            return self._is_selected()
        return enabled or None
