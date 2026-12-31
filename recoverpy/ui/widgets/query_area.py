"""Search field: Enter searches, as in any search box; pasted lines are kept."""

from __future__ import annotations

from textual import events
from textual.message import Message
from textual.widgets import TextArea

_NEW_LINE_KEYS = frozenset({"shift+enter", "ctrl+j", "alt+enter"})


class QueryArea(TextArea):
    class Submitted(Message):
        """The user pressed Enter."""

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "enter":
            self.post_message(self.Submitted())
        elif event.key in _NEW_LINE_KEYS:
            self.insert("\n")
        else:
            return
        event.stop()
        event.prevent_default()
