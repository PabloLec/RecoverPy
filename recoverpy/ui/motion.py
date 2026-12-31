"""Shared motion primitives so every screen animates the same way.

All helpers respect ``App.animation_level`` (``"none"`` disables them) and work
around a Textual quirk: while an ancestor fades, its descendants keep their old
composited background.

Nothing moves: a terminal can only move things by whole lines or columns, which
looks jerky, and each step lays the whole screen out again. Light changes are
smooth. What appears is faint first, never absent: the screen does not go black.
"""

from __future__ import annotations

from collections.abc import Iterable

from textual.widget import Widget

FAST = 0.15
BASE = 0.3
SLOW = 0.6
STAGGER = 0.07
EASE_OUT = "out_cubic"
_FAINT = 0.6  # lower, what is inside a card is darker than the card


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
        self.opacity = _FAINT

    @property
    def opacity(self) -> float:
        return self._widget.styles.opacity

    @opacity.setter
    def opacity(self, opacity: float) -> None:
        self._widget.styles.opacity = opacity
        settle(self._widget)


def fade_in(widget: Widget, *, delay: float = 0.0, duration: float = BASE) -> None:
    """Fade a widget from faint to opaque."""
    if enabled(widget):
        widget.app.animator.animate(
            _Fade(widget),
            "opacity",
            1.0,
            duration=duration,
            delay=delay,
            easing=EASE_OUT,
        )


def dim(widgets: Iterable[Widget]) -> None:
    """Keep widgets faint until they are brought in."""
    for widget in widgets:
        if enabled(widget):
            widget.styles.opacity = _FAINT


def bring_in(widgets: Iterable[Widget], *, delay: float = 0.0) -> None:
    """Light the parts of a screen up, one after the other."""
    for index, widget in enumerate(widgets):
        fade_in(widget, delay=delay + index * STAGGER)
