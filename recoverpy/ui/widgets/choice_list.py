"""A list whose every navigation key moves the choice, not only the view."""

from __future__ import annotations

from typing import ClassVar

from textual.binding import Binding, BindingType
from textual.reactive import reactive
from textual.widgets import ListView


class ChoiceList(ListView):
    """Textual only scrolls on these keys: Enter would then open a row that is
    no longer on the screen."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("home", "choose_first", "First", show=False),
        Binding("end", "choose_last", "Last", show=False),
        Binding("pageup", "choose_page(-1)", "Page up", show=False),
        Binding("pagedown", "choose_page(1)", "Page down", show=False),
    ]

    index: reactive[int | None]  # as Textual declares it

    def choose(self, index: int) -> None:
        """Move to a row, or to the closest one that exists."""
        self.index = index

    def action_choose_first(self) -> None:
        self.choose(0)

    def action_choose_last(self) -> None:
        self.choose(len(self) - 1)

    def action_choose_page(self, direction: int) -> None:
        row = self.highlighted_child
        height = row.outer_size.height if row is not None else 1
        rows = max(1, self.size.height // max(1, height))
        self.choose((self.index or 0) + direction * rows)
