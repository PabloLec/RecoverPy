"""Dialogs: a message, a question, the keyboard shortcuts."""

from __future__ import annotations

from collections.abc import Iterable
from typing import ClassVar, Literal

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, HorizontalGroup
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, Label

from recoverpy.ui import motion
from recoverpy.ui.widgets.rounded import Card, PillButton

# Messages may embed paths or device names: markup is never interpreted.


class MessageModal(ModalScreen[None]):
    """Something to read, closed with Enter or Escape."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "close", "Close", show=False)]

    def __init__(
        self,
        name: str,
        title: str,
        message: str = "",
        kind: Literal["primary", "success", "error"] = "primary",
    ) -> None:
        super().__init__(name=name, classes=f"-{kind}")
        self._title = title
        self._message = message

    def body(self) -> Iterable[Widget]:
        yield Label(self._message, id="modal-message", markup=False)

    def compose(self) -> ComposeResult:
        with Card(id="modal"):
            yield Label(self._title, id="modal-title", markup=False)
            yield from self.body()
            with Horizontal(id="modal-buttons"):
                yield PillButton("OK", id="ok-button", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#ok-button", Button).focus()
        motion.rise_in([self.query_one("#modal")])

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss()

    def action_close(self) -> None:
        self.dismiss()


class HelpModal(MessageModal):
    """The shortcuts of the screen below, as (key, action) rows."""

    def __init__(self, name: str, shortcuts: list[tuple[str, str]]) -> None:
        super().__init__(name, "Keyboard shortcuts")
        self._shortcuts = shortcuts

    def body(self) -> Iterable[Widget]:
        for key, action in self._shortcuts:
            yield HorizontalGroup(
                Label(key, classes="shortcut-key", markup=False), Label(action, markup=False)
            )


class ConfirmModal(ModalScreen[bool]):
    """Yes/No question. Dismisses with True only on explicit confirmation."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "answer(False)", "Cancel", show=False),
    ]

    def __init__(self, title: str, message: str, confirm_label: str) -> None:
        super().__init__(name="confirm-modal", classes="-warning")
        self._title = title
        self._message = message
        self._confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Card(id="modal"):
            yield Label(self._title, id="modal-title", markup=False)
            yield Label(self._message, id="modal-message", markup=False)
            with Horizontal(id="modal-buttons"):
                yield PillButton("Cancel", id="cancel-button")
                yield PillButton(self._confirm_label, id="confirm-button", variant="warning")

    def on_mount(self) -> None:
        self.query_one("#cancel-button", Button).focus()
        motion.rise_in([self.query_one("#modal")])

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "confirm-button")

    def action_answer(self, answer: bool) -> None:
        self.dismiss(answer)
