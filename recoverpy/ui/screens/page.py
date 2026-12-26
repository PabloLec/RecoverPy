"""The frame shared by the screens: where we are, the content, what can be done.

Everything lines up in one column, centred when the terminal is wider than it.
A screen gives its content (`compose_body`), its main actions (`ACTIONS`) and how
it uses the room (`LAYOUT`): a form is as tall as its fields and centred, a
workspace fills the terminal.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal, TypeVar

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen

from recoverpy.ui import motion
from recoverpy.ui.host import Host, host
from recoverpy.ui.widgets.actions import Action, ActionBar, Keys
from recoverpy.ui.widgets.top_bar import TopBar

ResultT = TypeVar("ResultT")


class PageScreen(Screen[ResultT]):
    ACTIONS: ClassVar[tuple[Action, ...]] = ()
    LAYOUT: ClassVar[Literal["-home", "-form", "-workspace"]] = "-workspace"
    ENTRANCE_DELAY: ClassVar[float] = 0.0

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.add_class(self.LAYOUT)
        self._actions_bar = ActionBar(*self.ACTIONS)

    @property
    def _app(self) -> Host:
        return host(self)

    def compose_header(self) -> ComposeResult:
        yield TopBar()

    def compose_body(self) -> ComposeResult:
        raise NotImplementedError

    def compose(self) -> ComposeResult:
        with Vertical(id="frame"):
            yield from self.compose_header()
            with Vertical(id="page"):
                yield from self.compose_body()
                if self.ACTIONS:
                    yield self._actions_bar
            yield Keys()

    def on_mount(self) -> None:
        # Textual also calls the `on_mount` of the screen itself.
        motion.rise_in(self.query(".card"), delay=self.ENTRANCE_DELAY)
