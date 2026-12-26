"""First line of a screen: the name of the application, then where we are."""

from __future__ import annotations

from textual.content import Content
from textual.widgets import Static

from recoverpy.lib.text.text_processing import printable_label
from recoverpy.ui.host import host

NAME = "RecoverPy"


class TopBar(Static):
    """Shows the source and the searched text once they are chosen."""

    def __init__(self) -> None:
        super().__init__(markup=False)

    def on_mount(self) -> None:
        trail = [
            part
            for text in host(self).trail
            for part in (
                ("  ›  ", "$border"),
                (printable_label(text), "$foreground-muted"),
            )
        ]
        self.update(Content.assemble((NAME, "bold $mark-line"), *trail))
