"""Drawing with round dots: a Braille character holds two columns of four."""

from __future__ import annotations

from collections.abc import Iterable

from textual.content import Content
from textual.geometry import Size
from textual.reactive import reactive
from textual.widget import Widget

from recoverpy.ui import motion
from recoverpy.ui.dot_font import DIGITS

# Bit of each dot in the Unicode Braille block, by (column, row).
_BITS = ((0x01, 0x02, 0x04, 0x40), (0x08, 0x10, 0x20, 0x80))


def dot_bit(x: int, y: int) -> int:
    return _BITS[x & 1][y & 3]


def braille(bits: int) -> str:
    return chr(0x2800 + bits) if bits else " "


def shape_dots(rows: Iterable[str]) -> list[tuple[int, int]]:
    return [
        (x, y) for y, row in enumerate(rows) for x, dot in enumerate(row) if dot == "#"
    ]


def _lines(rows: tuple[str, ...]) -> list[str]:
    width, height = (len(rows[0]) + 1) // 2, (len(rows) + 3) // 4
    cells = [[0] * width for _ in range(height)]
    for x, y in shape_dots(rows):
        cells[y // 4][x // 2] |= dot_bit(x, y)
    return ["".join(braille(bits) for bits in line) for line in cells]


_DIGIT_LINES = {digit: _lines(rows) for digit, rows in DIGITS.items()}
_HEIGHT = 3


class DotCount(Widget):
    """A number in large digits, which rolls up to its new value."""

    DEFAULT_CSS = "DotCount { width: auto; height: 3; }"

    shown: reactive[float] = reactive(0.0, repaint=False)

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.value = 0

    def show(self, value: int) -> None:
        if value == self.value:
            return
        rolls = value > self.value and motion.enabled(self)
        self.value = value
        if rolls:
            self.animate(
                "shown", float(value), duration=motion.SLOW, easing=motion.EASE_OUT
            )
        else:
            self.shown = float(value)

    def watch_shown(self, before: float, shown: float) -> None:
        """Most steps of the animation show the same number: nothing to draw."""
        old, new = str(round(before)), str(round(shown))
        if new != old:
            self.refresh(layout=len(new) != len(old))

    def _text(self) -> str:
        return str(round(self.shown))

    def get_content_width(self, container: Size, viewport: Size) -> int:
        large = sum(len(_DIGIT_LINES[digit][0]) for digit in self._text())
        # Leave room for the noun that follows.
        return large if large <= container.width - 9 else len(self._text())

    def render(self) -> Content:
        text = self._text()
        if self.size.width <= len(text):
            return Content("\n" * (_HEIGHT - 1) + text)
        return Content(
            "\n".join(
                "".join(_DIGIT_LINES[digit][row] for digit in text)
                for row in range(_HEIGHT)
            )
        )
