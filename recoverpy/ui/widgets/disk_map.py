"""Map of the source: what was read, where the text was found, what cannot be read."""

from __future__ import annotations

from textual.color import Color
from textual.content import Content
from textual.style import Style
from textual.widget import Widget

_CELL = "■"
_PLACES = 4096  # resolution kept, whatever the size of the widget


class DiskMap(Widget):
    """The cells follow the bytes of the source, line by line."""

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.clear()

    def clear(self) -> None:
        self._read = 0
        self._found: set[int] = set()
        self._unreadable: set[int] = set()
        self.refresh()

    @staticmethod
    def _place(offset: int, size: int) -> int:
        return min(offset * _PLACES // max(size, 1), _PLACES - 1)

    def show(
        self,
        *,
        read: int,
        size: int,
        found: list[int],
        unreadable: list[tuple[int, int]],
    ) -> None:
        """Add the offsets newly `found`; `unreadable` holds (start, end) ranges."""
        before = (self._read, len(self._found), len(self._unreadable))
        self._read = read * _PLACES // max(size, 1)
        self._found.update(self._place(offset, size) for offset in found)
        for start, end in unreadable:
            self._unreadable.update(
                range(self._place(start, size), self._place(end - 1, size) + 1)
            )
        if before != (self._read, len(self._found), len(self._unreadable)):
            self.refresh()

    def cells(self, count: int) -> list[str]:
        """State of `count` cells; what matters most in a cell wins."""
        states = [
            "read" if (index + 1) * _PLACES <= self._read * count else "unread"
            for index in range(count)
        ]
        for places, state in ((self._unreadable, "unreadable"), (self._found, "found")):
            for place in places:
                states[place * count // _PLACES] = state
        return states

    def render(self) -> Content:
        columns = max(1, (self.size.width + 1) // 2)
        rows = max(1, self.size.height)
        colors = self.app.theme_variables
        styles = {
            "unread": Style(foreground=Color.parse(colors["panel"])),
            "read": Style(foreground=Color.parse(colors["secondary"]).with_alpha(0.55)),
            "found": Style(foreground=Color.parse(colors["mark-line"])),
            "unreadable": Style(foreground=Color.parse(colors["warning"])),
        }
        states = self.cells(columns * rows)
        lines = [
            Content(" ").join(
                [
                    Content.styled(_CELL, styles[state])
                    for state in states[row : row + columns]
                ]
            )
            for row in range(0, len(states), columns)
        ]
        return Content("\n").join(lines)
