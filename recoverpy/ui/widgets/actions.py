"""The actions of a screen: its bindings, shown once each.

The main ones are buttons that carry their key, the others are in the footer.
A small terminal has no room for buttons: everything is then in the footer.
Whether an action is possible comes from `check_action` of the screen only.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal, NamedTuple

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.content import Content
from textual.screen import Screen
from textual.widgets import Button, Footer
from textual.widgets._footer import FooterKey

from recoverpy.ui.widgets.rounded import PillButton


class Action(NamedTuple):
    name: str
    label: str
    key: str
    variant: Literal["default", "primary"] = "default"


def _has_buttons(screen: Screen[object]) -> bool:
    return not (screen.has_class("-narrow") or screen.has_class("-short"))


class ActionButton(PillButton):
    def __init__(self, action: Action) -> None:
        super().__init__(
            Content.assemble(action.label, ("  " + action.key, "not bold dim")),
            id=f"{action.name.replace('_', '-')}-button",
            variant=action.variant,
        )
        self._action = action.name

    def refresh_state(self) -> None:
        """Greyed out if the action is not possible now, absent if it does not apply."""
        state = self.screen.check_action(self._action, ())
        self.display = state is not False
        self.disabled = not state

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        await self.screen.run_action(self._action)


class ActionBar(Horizontal):
    def __init__(self, *actions: Action) -> None:
        super().__init__()
        self._actions = actions

    @property
    def names(self) -> frozenset[str]:
        return frozenset(action.name for action in self._actions)

    def compose(self) -> ComposeResult:
        for action in self._actions:
            yield ActionButton(action)

    def on_mount(self) -> None:
        self.screen.bindings_updated_signal.subscribe(self, self._bindings_updated)
        self.refresh_state()

    def _bindings_updated(self, screen: Screen[object]) -> None:
        self.refresh_state()

    def refresh_state(self) -> None:
        for button in self.query(ActionButton):
            button.refresh_state()


class Keys(Footer):
    """The footer, without the actions that already have a button."""

    def __init__(self) -> None:
        super().__init__(show_command_palette=False)

    def compose(self) -> Iterable[FooterKey]:  # type: ignore[override]
        with_button: set[str] = set()
        if _has_buttons(self.screen):
            for bar in self.screen.query(ActionBar):
                with_button |= bar.names
        for widget in super().compose():
            if not (
                isinstance(widget, FooterKey)
                and widget.action.removeprefix("screen.") in with_button
            ):
                yield widget  # type: ignore[misc]

    def on_resize(self) -> None:
        self.refresh(recompose=True)
