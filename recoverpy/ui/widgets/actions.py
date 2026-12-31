"""The actions of a screen: its bindings, shown once each.

The main ones are buttons that carry their key, the others are in the footer.
A small terminal has no room for buttons: everything is then in the footer.
Whether an action is possible comes from `check_action` of the screen only.

Going back is on the left, going forward on the right, the main action last.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal, NamedTuple

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.content import Content
from textual.screen import Screen
from textual.widgets import Button, Footer, Static
from textual.widgets._footer import FooterKey

from recoverpy.ui.widgets.rounded import PillButton


class Action(NamedTuple):
    name: str
    label: str
    key: str
    variant: Literal["default", "primary"] = "default"
    back: bool = False  # leaves the screen


def _has_buttons(screen: Screen[object]) -> bool:
    return not (screen.has_class("-narrow") or screen.has_class("-short"))


class ActionButton(PillButton):
    # A click acts, it does not move the focus: the arrow keys stay on the
    # content, and no other button lights up when this one disappears.
    FOCUS_ON_CLICK = False

    def __init__(self, action: Action) -> None:
        super().__init__(
            Content.assemble(action.label, ("  " + action.key, "not bold dim")),
            id=f"{action.name.replace('_', '-')}-button",
            variant=action.variant,
        )
        self.action_name = action.name

    def refresh_state(self) -> None:
        """Greyed out if the action is not possible now, absent if it does not apply."""
        state = self.screen.check_action(self.action_name, ())
        self.display = state is not False
        self.disabled = not state

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        await self.screen.run_action(self.action_name)


class ActionBar(Horizontal):
    def __init__(self, *actions: Action) -> None:
        super().__init__()
        self._actions = actions

    @property
    def names(self) -> frozenset[str]:
        return frozenset(action.name for action in self._actions)

    def compose(self) -> ComposeResult:
        leaving = [action for action in self._actions if action.back]
        for action in leaving:
            yield ActionButton(action)
        if leaving:
            yield Static(classes="spacer")
        for action in self._actions:
            if not action.back:
                yield ActionButton(action)

    def on_mount(self) -> None:
        self.screen.bindings_updated_signal.subscribe(self, self._bindings_updated)
        self.refresh_state()

    def _bindings_updated(self, screen: Screen[object]) -> None:
        self.refresh_state()

    def emphasize(self, name: str) -> None:
        """Make this action the main one, also before the bar is shown."""
        self._actions = tuple(
            action._replace(variant="primary" if action.name == name else "default")
            for action in self._actions
        )
        for button in self.query(ActionButton):
            button.variant = "primary" if button.action_name == name else "default"

    def refresh_state(self) -> None:
        for button in self.query(ActionButton):
            button.refresh_state()


class Keys(Footer):
    """The footer, without the actions that already have a button."""

    def __init__(self) -> None:
        super().__init__(show_command_palette=False)
        self._shown: tuple[object, ...] = ()

    def _with_button(self) -> set[str]:
        if not _has_buttons(self.screen):
            return set()
        return {name for bar in self.screen.query(ActionBar) for name in bar.names}

    def _to_show(self) -> tuple[object, ...]:
        with_button = self._with_button()
        return tuple(
            (binding.key, binding.description, enabled)
            for _, binding, enabled, _ in self.screen.active_bindings.values()
            if binding.show and binding.action.removeprefix("screen.") not in with_button
        )

    def bindings_changed(self, screen: Screen[object]) -> None:
        """Textual builds every key again, at each call: once is enough, when
        what is shown changes."""
        to_show = self._to_show()
        if not self._bindings_ready or to_show != self._shown:
            super().bindings_changed(screen)
            if screen.app.app_focus:  # else Textual leaves the keys as they are
                self._shown = to_show

    def compose(self) -> Iterable[FooterKey]:  # type: ignore[override]
        with_button = self._with_button()
        for widget in super().compose():
            if not (
                isinstance(widget, FooterKey)
                and widget.action.removeprefix("screen.") in with_button
            ):
                yield widget  # type: ignore[misc]

    def on_resize(self) -> None:
        """The actions go from the buttons to the footer in a small terminal."""
        if self._bindings_ready:
            self.bindings_changed(self.screen)
