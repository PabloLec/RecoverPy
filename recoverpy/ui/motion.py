"""Shared motion primitives so every screen animates the same way.

All helpers respect ``App.animation_level`` (``"none"`` disables them) and fix
a Textual quirk: while an ancestor's opacity animates, descendants cache their
composited background, so they are refreshed once the animation completes.
"""

from __future__ import annotations

from collections.abc import Callable

from textual.widget import Widget

FAST = 0.15
BASE = 0.3
EASE_OUT = "out_cubic"


def enabled(widget: Widget) -> bool:
    """True when the app allows animations (users can turn them off)."""
    return widget.app.animation_level != "none"


def _settle(widget: Widget) -> None:
    for node in widget.walk_children(Widget, with_self=True):
        node.notify_style_update()
        node.refresh()


def fade_in(
    widget: Widget,
    *,
    delay: float = 0.0,
    duration: float = BASE,
    on_complete: Callable[[], None] | None = None,
) -> None:
    """Fade a widget from transparent to opaque."""
    if not enabled(widget):
        if on_complete is not None:
            on_complete()
        return

    def done() -> None:
        _settle(widget)
        if on_complete is not None:
            on_complete()

    widget.styles.opacity = 0.0
    widget.styles.animate(
        "opacity", 1.0, duration=duration, delay=delay, easing=EASE_OUT, on_complete=done
    )
