"""Label refreshed at every poll of the controller."""

from __future__ import annotations

from textual.visual import VisualType
from textual.widgets import Label


class LiveLabel(Label):
    """Skips an update that changes nothing: each one lays the whole screen out."""

    def update(self, content: VisualType = "", *, layout: bool = True) -> None:
        if content != self.content:
            super().update(content, layout=layout)
