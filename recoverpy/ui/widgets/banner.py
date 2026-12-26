"""Animated "RecoverPy" logo of the first screen.

It shows what the application does: the name comes out of raw bytes when the
screen opens. Then a light crosses it now and then, while a few bytes keep
changing on both sides.
"""

from __future__ import annotations

from itertools import groupby
from typing import NamedTuple

from rich.segment import Segment
from rich.style import Style
from textual.color import Color
from textual.geometry import Region, Size
from textual.reactive import reactive
from textual.strip import Strip
from textual.timer import Timer
from textual.widget import Widget

from recoverpy.ui.widgets.top_bar import NAME

_GLYPHS: dict[str, tuple[str, ...]] = {
    "R": ("██████▄", "██   ██", "██████▀", "██  ▀█▄", "██   ██"),
    "E": ("███████", "██     ", "█████  ", "██     ", "███████"),
    "C": ("▄██████", "██     ", "██     ", "██     ", "▀██████"),
    "O": ("▄█████▄", "██   ██", "██   ██", "██   ██", "▀█████▀"),
    "V": ("██   ██", "██   ██", "██   ██", "▀█▄ ▄█▀", "  ▀█▀  "),
    "P": ("██████▄", "██   ██", "██████▀", "██     ", "██     "),
    "Y": ("██   ██", "▀█▄ ▄█▀", "  ███  ", "  ███  ", "  ███  "),
}

# The letters, with a margin that keeps the bytes away.
ART: tuple[str, ...] = tuple(
    f"   {' '.join(_GLYPHS[letter][row] for letter in 'RECOVERPY')}   "
    for row in range(5)
)
ART_WIDTH = len(ART[0])

# Below these terminal dimensions the big logo is replaced by the name on one line.
MIN_ART_WIDTH = 90
MIN_ART_HEIGHT = 32

_FPS = 20
_DRAW_FRAMES = 20  # the name comes out of the bytes, left to right
_GLINT_EVERY = 120  # frames
_GLINT_FRAMES = 24
_GLINT_WIDTH = 9.0
_BYTES_EVERY = 4  # frames; one line of bytes changes each time
_BYTES_ALPHA = 0.30
_BYTES_FADE = 12  # columns, at both ends of the screen
_WHITE = Color(255, 255, 255)


def noise(x: int, y: int) -> float:
    """Deterministic pseudo-random value in [0, 1) for a cell."""
    seed = (x * 374761393 + y * 668265263) & 0xFFFFFFFF
    seed = ((seed ^ (seed >> 13)) * 1274126177) & 0xFFFFFFFF
    return (seed & 0xFFFF) / 0x10000


class _Look(NamedTuple):
    lettered: bool = False
    alpha: float = 0.0
    light: float = 0.0  # share of white


class Banner(Widget):
    """The big logo, or the name on one line when the terminal is small."""

    DEFAULT_CSS = "Banner { width: 100%; height: auto; }"

    compact: reactive[bool] = reactive(False, layout=True)

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self._timer: Timer | None = None
        self._frame = 0
        self._ages = [0] * len(ART)  # how many times the bytes of a line changed

    # ---------------------------------------------------------------- animation
    def on_mount(self) -> None:
        if self.app.animation_level == "none":
            self._frame = _DRAW_FRAMES + 1  # the drawn logo at once
        self._timer = self.set_interval(1 / _FPS, self._advance, pause=True)
        self.resume_animation()

    def resume_animation(self) -> None:
        """Start the animation, unless there is nothing to animate."""
        if (
            self._timer is not None
            and not self.compact
            and self.app.animation_level != "none"
        ):
            self._timer.resume()

    def pause_animation(self) -> None:
        if self._timer is not None:
            self._timer.pause()

    def _advance(self) -> None:
        """Repaint only the lines that change: the logo is still most of the time."""
        was_moving = self._name_moves()
        self._frame += 1
        if was_moving or self._name_moves():
            self.refresh()
        elif self._frame % _BYTES_EVERY == 0:
            line = self._frame // _BYTES_EVERY * 2 % len(ART)
            self._ages[line] += 1
            self.refresh(Region(0, line, self.size.width, 1))

    def _name_moves(self) -> bool:
        return self._frame <= _DRAW_FRAMES or self._glint_center() is not None

    def _glint_center(self) -> float | None:
        """Column of the light for this frame, if there is one."""
        cycle = (self._frame - _DRAW_FRAMES) % _GLINT_EVERY - (
            _GLINT_EVERY - _GLINT_FRAMES
        )
        if self._frame < _DRAW_FRAMES or cycle < 0:
            return None
        return -_GLINT_WIDTH + (ART_WIDTH + 3 * _GLINT_WIDTH) * cycle / _GLINT_FRAMES

    # ---------------------------------------------------------------- sizing
    def update_layout_for(self, width: int, height: int) -> None:
        self.compact = width < MIN_ART_WIDTH or height < MIN_ART_HEIGHT

    def watch_compact(self, compact: bool) -> None:
        if compact:
            self.pause_animation()
        else:
            self.resume_animation()

    def get_content_height(self, container: Size, viewport: Size, width: int) -> int:
        return 1 if self.compact else len(ART)

    # ---------------------------------------------------------------- rendering
    def _byte_cell(self, x: int, y: int, width: int) -> tuple[str, _Look]:
        index, within = divmod(x, 3)
        if within == 2:
            return " ", _Look()
        # About one byte in five changes when its line does.
        age = (self._ages[y] + int(noise(index, y + 50) * 5)) // 5
        byte = f"{int(noise(index + age * 131, y) * 256):02x}"
        edge = min(1.0, (min(x, width - 1 - x) + 1) / _BYTES_FADE)
        depth = 0.5 + 0.5 * noise(index, y + 90)
        return byte[within], _Look(alpha=round(_BYTES_ALPHA * edge * depth, 2))

    def _cells(self, y: int, width: int) -> list[tuple[str, _Look]]:
        if self.compact:
            left = max(0, width - len(NAME)) // 2
            return [(" ", _Look())] * left + [(char, _Look(True, 1.0)) for char in NAME]
        left = max(0, width - ART_WIDTH) // 2
        drawn = ART_WIDTH * min(1.0, self._frame / _DRAW_FRAMES)
        glint = self._glint_center()
        cells: list[tuple[str, _Look]] = []
        for x in range(width):
            column = x - left
            # The edge is ragged: the bytes do not give way all together.
            if not 0 <= column < min(ART_WIDTH, drawn * (1 + 0.25 * noise(x // 3, y))):
                cells.append(self._byte_cell(x, y, width))
                continue
            light = (
                0.0
                if glint is None
                else 1.0 - abs(column + y * 1.5 - glint) / _GLINT_WIDTH
            )
            cells.append(
                (ART[y][column], _Look(True, 1.0, round(max(0.0, light) * 0.7, 2)))
            )
        return cells

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        colors = self.app.theme_variables
        behind = self.background_colors[1]
        letters, bytes_ = (
            Color.parse(colors["mark-line"]),
            Color.parse(colors["foreground"]),
        )

        def style(look: _Look) -> Style:
            color = letters.blend(_WHITE, look.light) if look.lettered else bytes_
            shown = behind.blend(color, look.alpha)
            bold = look.lettered and self.compact
            return Style(color=shown.rich_color, bgcolor=behind.rich_color, bold=bold)

        segments = [
            Segment("".join(char for char, _ in group), style(look))
            for look, group in groupby(self._cells(y, width), key=lambda cell: cell[1])
        ]
        return Strip(segments).adjust_cell_length(width, style(_Look()))
