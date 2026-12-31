"""Map of the source: what was read, where the text was found, what cannot be read."""

from __future__ import annotations

from itertools import groupby

from textual.color import Color
from textual.content import Content
from textual.style import Style
from textual.timer import Timer
from textual.widget import Widget

from recoverpy.ui import motion

_CELL = "●"
_FPS = 25
_FRESH_FRAMES = 20  # a new result starts white
_BEAT_FRAMES = 30  # of the place being read
_PLACES = 4096  # resolution kept, whatever the size of the widget


class DiskMap(Widget):
    """The cells follow the bytes of the source, line by line."""

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self._timer: Timer | None = None
        self._frame = 0
        self._reading = False
        self._fresh: dict[int, int] = {}  # place -> frame of its discovery
        self.clear()

    def on_mount(self) -> None:
        self._timer = self.set_interval(1 / _FPS, self._advance, pause=True)

    def _advance(self) -> None:
        self._frame += 1
        self._fresh = {
            place: born
            for place, born in self._fresh.items()
            if self._frame - born < _FRESH_FRAMES
        }
        if self._timer is not None and not self._reading and not self._fresh:
            self._timer.pause()
        self.refresh()

    def clear(self) -> None:
        self._read = 0
        self._found: set[int] = set()
        self._unreadable: set[int] = set()
        self._fresh.clear()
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
        reading: bool = False,
    ) -> None:
        """Add the offsets newly `found`; `unreadable` holds (start, end) ranges."""
        before = (self._read, len(self._found), len(self._unreadable))
        self._read = read * _PLACES // max(size, 1)
        places = {self._place(offset, size) for offset in found} - self._found
        self._found |= places
        self._reading = reading
        animated = False
        if self._timer is not None and motion.enabled(self) and (reading or places):
            animated = True
            self._fresh.update(dict.fromkeys(places, self._frame))
            self._timer.resume()
        for start, end in unreadable:
            self._unreadable.update(
                range(self._place(start, size), self._place(end - 1, size) + 1)
            )
        # The animation already draws what changed at its next image.
        if not animated and before != (self._read, len(self._found), len(self._unreadable)):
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
        count = columns * rows
        states = self.cells(count)
        cells = [styles[state] for state in states]
        if self._reading and motion.enabled(self):
            head = min(self._read * count // _PLACES, count - 1)
            if states[head] == "unread":
                beat = 0.35 + 0.65 * abs(
                    self._frame % _BEAT_FRAMES * 2 / _BEAT_FRAMES - 1
                )
                bright = Color.parse(colors["foreground"]).with_alpha(beat)
                cells[head] = Style(foreground=bright)
        for place, born in self._fresh.items():
            age = (self._frame - born) / _FRESH_FRAMES
            fresh = Color(255, 255, 255).blend(
                Color.parse(colors["mark-line"]), min(1.0, age)
            )
            cells[place * count // _PLACES] = Style(foreground=fresh)
        lines = [_line(cells[row : row + columns]) for row in range(0, count, columns)]
        return Content("\n").join(lines)


def _line(cells: list[Style]) -> Content:
    """Neighbours of the same colour are drawn together: far fewer parts to style."""
    runs = [(f"{_CELL} " * len(list(run)), style) for style, run in groupby(cells)]
    return Content.assemble(*runs).rstrip()
