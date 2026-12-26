"""Filled shapes with rounded corners: cards, buttons, fields and rows.

A terminal has no curves. Each cell of a corner is drawn with the quarter block
and the two shades that come closest to the curve crossing it, as a font is
smoothed on a screen.
"""

from __future__ import annotations

from functools import lru_cache
from math import ceil, hypot
from typing import NamedTuple, TypeVar

from rich.segment import Segment
from rich.style import Style
from textual.app import ComposeResult
from textual.color import Color
from textual.containers import Vertical
from textual.content import Content
from textual.geometry import Region
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Button, Checkbox, Input, Label, ListItem, Select
from textual.widgets._select import SelectCurrent

from recoverpy.ui import motion

# By quarters filled: 1 top left, 2 top right, 4 bottom left, 8 bottom right.
_QUARTERS = " ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"
_SAMPLES = 8

SelectType = TypeVar("SelectType")


class _Corner(NamedTuple):
    char: str
    ink: float  # share of the shape's colour, in the filled quarters
    paper: float  # and in the others


def _inside(x: float, y: float, height: int, radius: float, inset: float) -> bool:
    """Is a point in the left end of the shape? A line is two columns high."""
    top, bottom = inset, 2 * height - inset
    if not top <= y <= bottom:
        return False
    center = min(max(y, top + radius), bottom - radius)
    return x >= radius or hypot(radius - x, y - center) <= radius


@lru_cache(maxsize=512)
def _corner(
    column: int, line: int, height: int, radius: float, inset: float
) -> _Corner:
    steps = [(step + 0.5) / _SAMPLES for step in range(_SAMPLES)]
    covers = [
        sum(
            _inside(column + (right + x) / 2, 2 * line + low + y, height, radius, inset)
            for x in steps
            for y in steps
        )
        / _SAMPLES**2
        for low in (0, 1)
        for right in (0, 1)
    ]

    def fit(pattern: int) -> tuple[float, float, float]:
        groups: tuple[list[float], list[float]] = ([], [])
        for quarter, cover in enumerate(covers):
            groups[pattern >> quarter & 1].append(cover)
        paper, ink = (sum(group) / len(group) if group else 0.0 for group in groups)
        error = sum(
            (cover - (ink if pattern >> quarter & 1 else paper)) ** 2
            for quarter, cover in enumerate(covers)
        )
        return error, ink, paper

    pattern = min(range(16), key=lambda pattern: fit(pattern)[0])
    _, ink, paper = fit(pattern)
    return _Corner(_QUARTERS[pattern], round(ink, 2), round(paper, 2))


_MIRROR = str.maketrans("▘▝▖▌▞▛▗▚▐▜▙▟", "▝▘▗▐▚▜▖▞▌▛▟▙")


def _round(
    widget: Widget, strips: list[Strip], crop: Region, *, radius: float, inset: float
) -> list[Strip]:
    """Cut the corners out of the rendered lines of a widget."""
    width, height = widget.outer_size
    behind, color = widget.background_colors
    # What was really painted: Textual fades a widget further than it tells.
    painted = next((segment.style for strip in strips for segment in strip), None)
    if (
        painted is not None
        and painted.bgcolor is not None
        and painted.bgcolor.triplet is not None
    ):
        color = Color(*painted.bgcolor.triplet)
    end = ceil(radius)
    if width < 2 * end or behind == color:
        return strips

    def style(ink: float, paper: float) -> Style:
        return Style(
            color=behind.blend(color, ink).rich_color,
            bgcolor=behind.blend(color, paper).rich_color,
        )

    for line in range(max(0, crop.y), min(height, crop.bottom)):
        curved = min(2 * line, 2 * (height - line - 1)) < radius + inset
        if not curved:
            continue
        corners = [
            _corner(column, line, height, radius, inset) for column in range(end)
        ]
        left = [Segment(char, style(ink, paper)) for char, ink, paper in corners]
        right = [
            Segment(char.translate(_MIRROR), style(ink, paper))
            for char, ink, paper in reversed(corners)
        ]
        if inset and line in (0, height - 1):
            edge = "▄" if line == 0 else "▀"
            middle = Strip(
                [Segment(edge * (width - 2 * end), style(1.0, 0.0))], width - 2 * end
            )
        else:
            # Only the part of the line between the corners is kept.
            whole = strips[line - crop.y]
            before = (
                Strip([Segment(" " * crop.x)], crop.x) if crop.x else Strip.blank(0)
            )
            after = Strip.blank(max(0, width - crop.right))
            middle = Strip.join([before, whole, after]).crop(end, width - end)
        strips[line - crop.y] = Strip.join(
            [Strip(left, end), middle, Strip(right, end)]
        ).crop(crop.x, crop.right)
    return strips


def _round_control(widget: Widget, strips: list[Strip], crop: Region) -> list[Strip]:
    """A button or a field: both ends are half circles."""
    return _round(widget, strips, crop, radius=widget.outer_size.height, inset=0)


class PillButton(Button):
    def render_lines(self, crop: Region) -> list[Strip]:
        return _round_control(self, super().render_lines(crop), crop)


class RoundInput(Input):
    def render_lines(self, crop: Region) -> list[Strip]:
        return _round_control(self, super().render_lines(crop), crop)


class RoundLabel(Label):
    """A value shown as in a field, that another screen changes."""

    def render_lines(self, crop: Region) -> list[Strip]:
        return _round_control(self, super().render_lines(crop), crop)


class _RoundCurrent(SelectCurrent):
    def render_lines(self, crop: Region) -> list[Strip]:
        return _round_control(self, super().render_lines(crop), crop)


class RoundSelect(Select[SelectType]):
    def compose(self) -> ComposeResult:
        for widget in super().compose():
            yield _RoundCurrent(self.prompt) if type(widget) is SelectCurrent else widget


class RoundCheckbox(Checkbox):
    BUTTON_INNER = "○"

    def watch_value(self) -> None:
        self.BUTTON_INNER = "●" if self.value else "○"  # pyright: ignore[reportConstantRedefinition]
        super().watch_value()

    def render_lines(self, crop: Region) -> list[Strip]:
        return _round_control(self, super().render_lines(crop), crop)


class RoundRow(ListItem):
    """Line of a list: its highlight has round ends."""

    def render_lines(self, crop: Region) -> list[Strip]:
        return _round(self, super().render_lines(crop), crop, radius=1, inset=0)


class Card(Vertical):
    """A section of a screen. Its titles are inside, on the first line."""

    def __init__(
        self,
        *children: Widget,
        title: str = "",
        id: str | None = None,
        classes: str = "",
    ) -> None:
        super().__init__(*children, id=id, classes=f"card {classes}".strip())
        self._title = title
        self._note = ""
        self.set_class(bool(title), "-titled")

    @property
    def title(self) -> str:
        return self._title

    @title.setter
    def title(self, title: str) -> None:
        if title != self._title:
            self._title = title
            self.set_class(bool(title), "-titled")
            self.refresh()

    @property
    def note(self) -> str:
        """Short text at the right of the title."""
        return self._note

    @note.setter
    def note(self, note: str) -> None:
        if note != self._note:
            self._note = note
            self.refresh()

    def acknowledge(self) -> None:
        """Light the whole card up for a moment."""
        if motion.enabled(self):
            self.glow = 0.3
            self.animate("glow", 0.0, duration=motion.SLOW, easing=motion.EASE_OUT)

    def watch_glow(self, glow: float) -> None:
        self.styles.clear_rule("background")
        if glow > 0.0:
            self.styles.background = self.styles.background.blend(
                Color.parse(self.app.theme_variables["primary"]), glow
            )
        motion.settle(self)

    def render_lines(self, crop: Region) -> list[Strip]:
        strips = super().render_lines(crop)
        if self.outer_size.height >= 3 and self._title and crop.y <= 1 < crop.bottom:
            strips[1 - crop.y] = self._heading().crop(crop.x, crop.right)
        # The curve stops where the title starts.
        radius = min(4, self.styles.padding.left + 1)
        return _round(self, strips, crop, radius=radius, inset=1)

    def _heading(self) -> Strip:
        """Plain text only: a note may hold a name read on the disk."""
        # Inside the curve, and level with the text of the lists.
        width, margin = self.outer_size.width, self.styles.padding.left + 1
        _, background = self.background_colors
        colors = self.app.theme_variables

        def style(name: str, *, bold: bool = False) -> Style:
            color = background.blend(Color.parse(colors[name]), self.opacity)
            return Style(
                color=color.rich_color, bgcolor=background.rich_color, bold=bold
            )

        room = max(0, width - 2 * margin)
        title = Content(self._title).truncate(room, ellipsis=True)
        note = Content(self._note).truncate(
            max(0, room - title.cell_length - 2), ellipsis=True
        )
        gap = max(0, room - title.cell_length - note.cell_length)
        marked = "mark-line" if self.has_pseudo_class("focus-within") else "foreground"
        shown = "warning" if self.has_class("-warning") else "secondary"
        strip = Strip(
            [
                Segment(" " * margin, style("foreground")),
                Segment(title.plain, style(marked, bold=True)),
                Segment(" " * gap, style("foreground")),
                Segment(note.plain, style(shown)),
            ]
        )
        return strip.adjust_cell_length(width, style("foreground"))
