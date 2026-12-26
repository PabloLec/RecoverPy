"""Shared motion primitives so every screen animates the same way.

All helpers respect ``App.animation_level`` (``"none"`` disables them) and work
around a Textual quirk: while an ancestor fades, its descendants keep their old
composited background.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from textual.css.scalar import ScalarOffset
from textual.geometry import Offset
from textual.widget import Widget

FAST = 0.15
BASE = 0.3
SLOW = 0.6
STAGGER = 0.07
EASE_OUT = "out_cubic"


def enabled(widget: Widget) -> bool:
    """True when the app allows animations (users can turn them off)."""
    return widget.app.animation_level != "none"


def settle(widget: Widget) -> None:
    """Repaint what is inside a widget whose background or opacity changed."""
    for node in widget.walk_children(Widget, with_self=True):
        node.notify_style_update()
        node.refresh()


class _Fade:
    """Opacity of a widget, whose content is repainted at each step."""

    def __init__(self, widget: Widget) -> None:
        self._widget = widget
        self.opacity = 0.0

    @property
    def opacity(self) -> float:
        return self._widget.styles.opacity

    @opacity.setter
    def opacity(self, opacity: float) -> None:
        self._widget.styles.opacity = opacity
        settle(self._widget)


def fade_in(widget: Widget, *, delay: float = 0.0, duration: float = BASE) -> None:
    """Fade a widget from transparent to opaque."""
    if enabled(widget):
        widget.app.animator.animate(
            _Fade(widget),
            "opacity",
            1.0,
            duration=duration,
            delay=delay,
            easing=EASE_OUT,
        )


def slide_in(
    widget: Widget, start: Offset, *, delay: float = 0.0, duration: float = BASE
) -> None:
    """Fade a widget in while it moves from `start` to its place."""
    if not enabled(widget):
        return
    # Through the styles: a widget removed meanwhile has no screen to measure.
    widget.styles.offset = (start.x, start.y)
    target: Any = ScalarOffset.from_offset((0, 0))  # animated by the styles themselves
    widget.styles.animate(
        "offset",
        target,
        duration=duration,
        delay=delay,
        easing=EASE_OUT,
    )
    fade_in(widget, delay=delay, duration=duration)


def hide(widgets: Iterable[Widget]) -> None:
    """Keep widgets out of sight until they are brought in."""
    for widget in widgets:
        if enabled(widget):
            widget.styles.opacity = 0.0


def rise_in(widgets: Iterable[Widget], *, delay: float = 0.0) -> None:
    """Bring the parts of a screen in, one after the other, from just below."""
    for index, widget in enumerate(widgets):
        slide_in(widget, Offset(0, 2), delay=delay + index * STAGGER)
