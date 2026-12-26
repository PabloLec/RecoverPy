"""Animated "RecoverPy" logo of the first screen.

It shows what the application does: grains scattered over the screen come
together and form the name, which then gains its depth. A light crosses it now
and then, while stray grains drift on both sides.

The animation follows the clock: a busy application shows fewer images of it,
not a slower one.
"""

from __future__ import annotations

from itertools import groupby
from time import monotonic
from typing import NamedTuple

from rich.segment import Segment
from rich.style import Style
from textual.color import Color
from textual.geometry import Size
from textual.reactive import reactive
from textual.strip import Strip
from textual.timer import Timer
from textual.widget import Widget

from recoverpy.ui.dot_font import LOGO
from recoverpy.ui.widgets.dots import braille, dot_bit, shape_dots
from recoverpy.ui.widgets.top_bar import NAME

_DOTS = shape_dots(LOGO)
DEPTH = 4  # dots, towards the bottom right
LOGO_COLUMNS = (len(LOGO[0]) + DEPTH + 1) // 2
LOGO_LINES = (len(LOGO) + DEPTH + 3) // 4

# Below these terminal dimensions the big logo is replaced by the name on one line.
MIN_WIDTH = 92
MIN_HEIGHT = 32

_REDRAWS_PER_SECOND = 30
_START_DELAY = 0.7  # seconds: the application is still building its first screen
_LONGEST_STEP = 0.1  # seconds; after a longer stall the grains do not jump
# Durations below are in frames, of which this many last one second.
_FPS = 24
_GATHER_FRAMES = 26  # flight of one grain
_GATHER_SPREAD = 14  # the last letters start later
_GATHERED = _GATHER_FRAMES + _GATHER_SPREAD
_RAISED = _GATHERED + 3 * DEPTH  # the depth grows behind the letters
_GLINT_EVERY = 150  # frames
_GLINT_FRAMES = 30
_GLINT_WIDTH = 10.0
_DRIFT_EVERY = 2  # frames: each grain moves in its turn, not all together
_GRAIN_SPACE = 26  # dots of the sides for one stray grain
_GRAIN_ALPHA = 0.42
_WHITE = Color(255, 255, 255)


def noise(x: int, y: int) -> float:
    """Deterministic pseudo-random value in [0, 1)."""
    seed = (x * 374761393 + y * 668265263) & 0xFFFFFFFF
    seed = ((seed ^ (seed >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((seed ^ (seed >> 16)) & 0xFFFF) / 0x10000


class _Look(NamedTuple):
    lettered: float = 0.0  # from a stray grain to a part of the name
    tone: float = 0.0  # from the light top of the letters to their darker bottom
    alpha: float = 0.0
    light: float = 0.0  # share of white
    bold: bool = False


_FREE = (0, _Look())
_SHADOW = _Look(1.0, 1.0, alpha=0.38)
_Cells = dict[tuple[int, int], tuple[int, _Look]]


class _Grain(NamedTuple):
    """The flight of a dot of the letters, for one width of the screen."""

    start: float  # frame
    x: int  # where it ends
    y: int
    away_x: float  # how far from there it starts
    away_y: float
    looks: tuple[_Look, ...]  # by tenths of the way


def _flights(width: int, left: int) -> list[_Grain]:
    looks: dict[float, tuple[_Look, ...]] = {}
    grains: list[_Grain] = []
    for index, (x, y) in enumerate(_DOTS):
        tone = round(y // 4 * 4 / len(LOGO), 2)
        if tone not in looks:
            looks[tone] = tuple(
                _Look(tenth / 10, tone, 0.25 + 0.075 * tenth) for tenth in range(11)
            )
        end = 2 * left + x
        grains.append(
            _Grain(
                _GATHER_SPREAD * x / len(LOGO[0]),
                end,
                y,
                noise(index, 1) * width * 2 - end,
                noise(index, 2) * LOGO_LINES * 4 - y,
                looks[tone],
            )
        )
    return grains


def _put(cells: _Cells, x: int, y: int, look: _Look) -> None:
    """Add a dot; a cell has one colour, that of its most visible dot."""
    place = (x // 2, y // 4)
    found = cells.get(place)
    if found is None:
        cells[place] = (dot_bit(x, y), look)
    else:
        bits, shown = found
        cells[place] = (bits | dot_bit(x, y), shown if shown is look else max(shown, look))


class Banner(Widget):
    """The big logo, or the name on one line when the terminal is small."""

    DEFAULT_CSS = "Banner { width: 100%; height: auto; }"

    compact: reactive[bool] = reactive(False, layout=True)

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self._timer: Timer | None = None
        self._frame = 0.0
        self._start = 0.0  # time
        self._last_step = 0.0
        self._cells: _Cells = {}
        self._still: _Cells = {}  # the finished name, and the width it was drawn for
        self._still_width = -1
        self._flights: list[_Grain] = []
        self._flights_width = -1
        self._drawn: tuple[float, int] | None = None  # (frame, width) of the cells

    # ---------------------------------------------------------------- animation
    def on_mount(self) -> None:
        if self.app.animation_level == "none":
            self._frame = _RAISED  # the whole name at once
        self._timer = self.set_interval(1 / _REDRAWS_PER_SECOND, self._advance, pause=True)
        self._start = monotonic() + _START_DELAY
        self.resume_animation()

    def resume_animation(self) -> None:
        """Start the animation, unless there is nothing to animate."""
        if (
            self._timer is not None
            and not self.compact
            and self.app.animation_level != "none"
        ):
            self._last_step = monotonic()
            self._timer.resume()

    def pause_animation(self) -> None:
        if self._timer is not None:
            self._timer.pause()

    def _advance(self) -> None:
        now, before = monotonic(), self._frame
        elapsed, self._last_step = now - self._last_step, now
        if now < self._start:
            return
        self._frame += min(elapsed, _LONGEST_STEP) * _FPS
        moving = before <= _RAISED or self._glint_center() is not None
        if moving or before // _DRIFT_EVERY != self._frame // _DRIFT_EVERY:
            self.refresh()

    def _glint_center(self) -> float | None:
        """Column of the light for this frame, if there is one."""
        cycle = (self._frame - _RAISED) % _GLINT_EVERY - (_GLINT_EVERY - _GLINT_FRAMES)
        if self._frame < _RAISED or cycle < 0:
            return None
        return -_GLINT_WIDTH + (LOGO_COLUMNS + 3 * _GLINT_WIDTH) * cycle / _GLINT_FRAMES

    # ---------------------------------------------------------------- sizing
    def update_layout_for(self, width: int, height: int) -> None:
        self.compact = width < MIN_WIDTH or height < MIN_HEIGHT

    def watch_compact(self, compact: bool) -> None:
        if compact:
            self.pause_animation()
        else:
            self.resume_animation()

    def get_content_height(self, container: Size, viewport: Size, width: int) -> int:
        return 1 if self.compact else LOGO_LINES

    # ---------------------------------------------------------------- drawing
    def _draw(self, width: int) -> _Cells:
        left = max(0, width - LOGO_COLUMNS) // 2
        cells: _Cells = {}
        self._put_grains(cells, width, left)
        if self._frame < _RAISED:
            self._put_letters(cells, width, left)
            self._put_depth(cells, left)
            return cells
        # From now on the letters stay where they are: they are drawn once.
        if self._still_width != width:
            self._still, self._still_width = {}, width
            self._put_letters(self._still, width, left)
            self._put_depth(self._still, left)
        cells.update(self._still)
        glint = self._glint_center()
        if glint is not None:
            for (x, y), (bits, look) in self._still.items():
                light = round(
                    0.7 * (1.0 - abs(2 * y + x - left - glint) / _GLINT_WIDTH), 1
                )
                if light > 0 and look is not _SHADOW:
                    cells[x, y] = (bits, look._replace(light=light))
        return cells

    def _put_letters(self, cells: _Cells, width: int, left: int) -> None:
        """The grains of the letters, on their way or arrived."""
        if self._flights_width != width:
            self._flights, self._flights_width = _flights(width, left), width
        for start, x, y, away_x, away_y, looks in self._flights:
            progress = (self._frame - start) / _GATHER_FRAMES
            if progress >= 1.0:
                _put(cells, x, y, looks[10])
                continue
            rest = (1.0 - max(0.0, progress)) ** 3
            _put(cells, int(x + away_x * rest), int(y + away_y * rest), looks[round(10 - 10 * rest)])

    def _put_depth(self, cells: _Cells, left: int) -> None:
        """A cell has one colour: the depth only takes those free of letters."""
        behind: dict[tuple[int, int], int] = {}
        for step in range(1, min(DEPTH, int(self._frame - _GATHERED) // 3) + 1):
            for x, y in _DOTS:
                place = (left + (x + step) // 2, (y + step) // 4)
                if cells.get(place, _FREE)[1].lettered < 1.0:
                    behind[place] = behind.get(place, 0) | dot_bit(x + step, y + step)
        cells.update({place: (bits, _SHADOW) for place, bits in behind.items()})

    def _put_grains(self, cells: _Cells, width: int, left: int) -> None:
        """Stray grains: slow, fewer and fainter near the edges of the screen."""
        side = 2 * (left - 2)
        if side <= 0:
            return
        appear = min(1.0, self._frame / _GATHERED)
        for index in range(2 * side * LOGO_LINES * 4 // _GRAIN_SPACE):
            speed = 0.04 + 0.12 * noise(index, 5)  # dots per frame
            at = (noise(index, 3) * side + self._frame * speed) % side
            edge = min(at, side - at) / side * 2
            alpha = round(
                _GRAIN_ALPHA * edge * appear * (0.4 + 0.6 * noise(index, 6)), 1
            )
            if alpha > 0:
                x = int(at) if index % 2 else 2 * width - 1 - int(at)
                _put(
                    cells, x, int(noise(index, 4) * LOGO_LINES * 4), _Look(alpha=alpha)
                )

    def _line(self, y: int, width: int) -> list[tuple[str, _Look]]:
        if self.compact:
            left = max(0, width - len(NAME)) // 2
            name = _Look(1.0, alpha=1.0, bold=True)
            return [(" ", _Look())] * left + [(char, name) for char in NAME]
        if self._drawn != (self._frame, width):
            self._cells, self._drawn = self._draw(width), (self._frame, width)
        found = (self._cells.get((x, y), _FREE) for x in range(width))
        return [(braille(bits), look) for bits, look in found]

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        colors = self.app.theme_variables
        behind = self.background_colors[1]
        letters, grains = (
            Color.parse(colors["mark-line"]),
            Color.parse(colors["foreground"]),
        )

        def style(look: _Look) -> Style:
            # The brand colour, a little lighter at the top and deeper at the bottom.
            toned = letters.blend(_WHITE, 0.4 * max(0.0, 0.6 - look.tone)).darken(
                0.1 * look.tone
            )
            color = grains.blend(toned, look.lettered).blend(_WHITE, look.light)
            shown = behind.blend(color, look.alpha)
            return Style(
                color=shown.rich_color, bgcolor=behind.rich_color, bold=look.bold
            )

        segments = [
            Segment("".join(char for char, _ in group), style(look))
            for look, group in groupby(self._line(y, width), key=lambda cell: cell[1])
        ]
        return Strip(segments).adjust_cell_length(width, style(_Look()))
