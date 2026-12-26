"""Block viewer: browse the blocks around a result and select those to save."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.geometry import Offset
from textual.widgets import Label, RichLog

from recoverpy.lib.application.models import (
    ControllerSnapshot,
    Preview,
    SourcePhase,
    Surroundings,
)
from recoverpy.lib.export.models import AddResult
from recoverpy.lib.search.models import Hit
from recoverpy.lib.storage.models import HealthState
from recoverpy.lib.text.text_processing import printable_block
from recoverpy.ui import motion
from recoverpy.ui.formatting import plural
from recoverpy.ui.host import sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.screens.page import PageScreen
from recoverpy.ui.widgets.actions import Action
from recoverpy.ui.widgets.rounded import Card

_UNPRINTABLE = r"·+"


class ResultScreen(PageScreen[None]):
    LAYOUT = "-workspace"
    BINDINGS: ClassVar[list[BindingType]] = [
        # Priority: the focusable RichLog would otherwise swallow left/right.
        Binding("left", "previous", "Previous", priority=True),
        Binding("right", "next", "Next", priority=True),
        Binding("a", "select_block", "Select"),
        Binding("a", "unselect_block", "Unselect"),
        Binding("f", "select_file", "Select file"),
        Binding("f", "unselect_file", "Unselect file"),
        Binding("s", "save", "Save"),
        Binding("b,escape", "go_back", "Back", key_display="b"),
    ]
    ACTIONS = (
        Action("go_back", "Back", "b", back=True),
        Action("select_block", "Select", "a"),
        Action("unselect_block", "Unselect", "a"),
        Action("select_file", "Select file", "f"),
        Action("unselect_file", "Unselect file", "f"),
        Action("save", "Save", "s", "primary"),
    )

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._block_index = 0
        self._block_count = 0
        self._hit: Hit | None = None
        self._preview: Preview | None = None
        self._ticket: int | None = None
        self._shown_index: int | None = None
        self._finding_file = False
        self._selected_count = 0
        self._offset = ""

    def compose_body(self) -> ComposeResult:
        # Recovered data is untrusted: markup stays disabled.
        self._content = RichLog(markup=False, wrap=True, min_width=1, id="block-content")
        self._card = Card(self._content, title="Block", id="block-card")
        self._changed = Label("Changed since the search", id="block-changed")
        yield self._changed
        yield self._card

    def on_mount(self) -> None:
        self._changed.display = False
        self.set_focus(self._content)

    def open_hit(self, hit: Hit) -> None:
        self._hit = hit
        self._navigate(hit.block_index)

    def _navigate(self, block_index: int) -> None:
        hit = self._hit if self._hit and self._hit.block_index == block_index else None
        self._block_index = block_index
        self._preview = None
        self._finding_file = False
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
        if self._finding_file and snapshot.surroundings is not None:
            self._finding_file = False
            self._select_found_file(snapshot.surroundings)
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
        if self._app.searched is not None:
            found = f"bold {colors['on-mark']} on {colors['primary']}"
            text.highlight_regex(self._app.searched, found)
        return text

    def _show_error(self, message: str) -> None:
        self._ticket = None
        self._preview = None
        self._finding_file = False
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
        # One main action at a time: select a block, then save the selection.
        self._actions_bar.emphasize("save" if self._selected_count else "select_block")
        sync_bindings(
            self,
            self._block_index,
            self._block_count,
            self._preview is None,
            selected,
            self._app.controller.surroundings_are_selected(),
            self._finding_file,
            self._selected_count > 0,
        )

    # ----------------------------------------------------------------- actions
    def action_previous(self) -> None:
        self._navigate(self._block_index - 1)

    def action_next(self) -> None:
        self._navigate(self._block_index + 1)

    def action_unselect_block(self) -> None:
        self._unselect(self._app.controller.remove_preview_from_selection)

    def action_unselect_file(self) -> None:
        self._unselect(self._app.controller.remove_surroundings_from_selection)

    def _unselect(self, remove: Callable[[], bool]) -> None:
        if not remove():
            self.notify("The selection cannot change while saving.", severity="warning")
        self._refresh_actions()

    def action_select_block(self) -> None:
        self._select(self._app.controller.add_preview_to_selection)

    def action_select_file(self) -> None:
        """Select the blocks of text around this one, once they are found."""
        self._finding_file = self._app.controller.request_surroundings()
        self._refresh_actions()

    def _select_found_file(self, found: Surroundings) -> None:
        controller = self._app.controller
        self._select(controller.add_surroundings_to_selection)
        if not controller.surroundings_are_selected():
            return
        if found.limited:
            self.notify("The file goes on: the selection is full.", severity="warning")
        elif found.unreadable:
            self.notify("The file may go on after an unreadable block.", severity="warning")

    def _select(self, add: Callable[..., AddResult]) -> None:
        result = add()
        if result is AddResult.CONFLICT:
            self._confirm_replace(add)
        elif result is AddResult.OTHER_SOURCE:
            self._confirm_new_selection(add)
        elif result not in (AddResult.ADDED, AddResult.ALREADY_SELECTED):
            self.notify(result.value.capitalize() + ".", severity="warning")
        self._refresh_actions()

    def _confirm_replace(self, add: Callable[..., AddResult]) -> None:
        def answered(confirmed: bool | None) -> None:
            if confirmed:
                add(replace=True)
                self._refresh_actions()

        self.app.push_screen(
            ConfirmModal(
                "Replace what is selected?",
                "It was selected with other bytes than those read now.",
                "Replace",
            ),
            answered,
        )

    def _confirm_new_selection(self, add: Callable[..., AddResult]) -> None:
        count = self._app.controller.selection.summary().count

        def answered(confirmed: bool | None) -> None:
            if confirmed and self._app.controller.discard_selection():
                add()
                self._refresh_actions()

        self.app.push_screen(
            ConfirmModal(
                "Start a new selection?",
                f"{plural(count, 'block')} of a previous search will be discarded without being saved.",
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
        elif action == "select_file":
            if self._app.controller.surroundings_are_selected():
                return False
            enabled = self._preview is not None and not self._finding_file
        elif action == "unselect_file":
            return self._app.controller.surroundings_are_selected()
        return enabled or None
