"""First line of every screen: the name of the application, then where we are."""

from __future__ import annotations

from textual.content import Content
from textual.style import Style
from textual.widgets import Static

from recoverpy.lib.text.text_processing import printable_label
from recoverpy.ui.host import host
from recoverpy.ui.theme import brand_gradient

NAME = "RecoverPy"


class TopBar(Static):
    """Shows the source and the searched text once they are chosen."""

    def __init__(self, *, trail: bool = True) -> None:
        super().__init__(markup=False)
        self._with_trail = trail

    def on_mount(self) -> None:
        gradient = brand_gradient()
        last = len(NAME) - 1
        name = [
            (letter, Style(foreground=gradient.get_color(index / last), bold=True))
            for index, letter in enumerate(NAME)
        ]
        trail = host(self).trail if self._with_trail else ()
        parts = [(f"   {printable_label(part)}", "$foreground-muted") for part in trail]
        self.update(Content.assemble(*name, *parts))
