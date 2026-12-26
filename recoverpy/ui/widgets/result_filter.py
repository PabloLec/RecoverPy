"""Field that keeps the results holding some words; hidden until asked for."""

from __future__ import annotations

from typing import Any, ClassVar

from textual import on
from textual.binding import Binding, BindingType
from textual.message import Message
from textual.widgets import Input

from recoverpy.ui.widgets.rounded import RoundInput


class ResultFilter(RoundInput):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "close", "Clear the filter"),
        Binding("down", "leave", "Results", show=False),
    ]

    class Left(Message):
        """The user goes back to the results."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(placeholder="Filter", **kwargs)
        self.display = False

    def open(self) -> None:
        self.display = True
        self.focus()

    def close(self) -> None:
        self.display = False
        self.value = ""

    def action_close(self) -> None:
        self.close()
        self.post_message(self.Left())

    @on(Input.Submitted)
    def action_leave(self) -> None:
        self.post_message(self.Left())
