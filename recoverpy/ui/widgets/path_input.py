"""A field for a path, that a file can be dropped on."""

from __future__ import annotations

import shlex
from urllib.parse import unquote, urlsplit

from textual import events

from recoverpy.ui.widgets.rounded import RoundInput


def dropped_path(text: str) -> str:
    """The path in what a terminal pastes when a file is dropped on it.

    Depending on the terminal it is quoted, its spaces are escaped, or it is a
    file URL. A path that is none of these, `C:\\Users` included, is kept.
    """
    path = text.strip()
    if path.startswith("file://"):
        path = unquote(urlsplit(path).path)
        return path[1:] if path[2:3] == ":" else path  # /C:/Users
    if len(path) > 1 and path[0] == path[-1] == '"':
        return path[1:-1]
    if path.startswith("'") or (path.startswith(("/", "~")) and "\\" in path):
        try:
            words = shlex.split(path)
        except ValueError:
            return path
        return words[0] if len(words) == 1 else path
    return path


class PathInput(RoundInput):
    def _on_paste(self, event: events.Paste) -> None:
        # Textual then calls the handler of `Input`, which inserts the text.
        event.text = dropped_path(event.text)
