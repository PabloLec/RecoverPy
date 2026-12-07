"""Reusable modal screen helpers for user-facing messages and confirmations."""

from collections.abc import Callable
from typing import Any, ClassVar, Literal

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.color import Color
from textual.containers import Horizontal, HorizontalGroup, Vertical, VerticalGroup
from textual.css.scalar import ScalarOffset
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, Label

from recoverpy.log.logger import log
from recoverpy.ui import motion

ModalKind = Literal["info", "error", "success", "help"]

_BACKDROP_ALPHA = 0.7  # keep in sync with `Modal { background: ... 70% }`
_HELP_HEADER ="Available shortcuts:"
_SAVED_PREFIX = "Saved results to "

_KIND_LOOK: dict[str, tuple[str, str]] = {
    # kind: (icon, title)
    "info": ("ℹ", "Information"),
    "error": ("✖", "An error occurred"),
    "success": ("✔", "Saved"),
    "help": ("?", "Keyboard shortcuts"),
}


def _modal_kind(name: str) -> ModalKind:
    if "error" in name:
        return "error"
    if name == "save-modal":
        return "success"
    if name == "keyboard-help-modal":
        return "help"
    return "info"


def slide_up(widget: Widget, rows: int, duration: float) -> None:
    """Entrance effect: start `rows` lower and glide into place."""
    widget.styles.offset = (0, rows)
    target: Any = ScalarOffset.from_offset((0, 0))  # ScalarAnimation handles it
    widget.styles.animate("offset", target, duration=duration, easing="out_cubic")


def _pretty_key(key: str) -> str:
    """Render binding keys like a keyboard legend: "ctrl+q" -> "Ctrl+Q"."""
    if "+" not in key or len(key) == 1:
        return key
    return "+".join(part.capitalize() for part in key.split("+"))


def _parse_shortcuts(message: str) -> tuple[list[tuple[str, str]], str]:
    """Split the app keyboard-help text into (key, description) rows and a footnote."""
    lines = message.splitlines()
    if not lines or lines[0].strip() != _HELP_HEADER:
        return [], message
    rows: list[tuple[str, str]] = []
    index = 1
    for index, line in enumerate(lines[1:], start=1):
        if not line.strip():
            break
        key, separator, description = line.partition(": ")
        if not separator:
            return [], message
        rows.append((_pretty_key(key.strip()), description.strip()))
    else:
        index = len(lines)
    footnote = "\n".join(line for line in lines[index:] if line.strip())
    return rows, footnote


class Modal(ModalScreen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "close", "Close", show=False)]

    def __init__(self, name: str, message: str, callback: Callable | None = None):  # type: ignore
        super().__init__(name=name)
        self._message = message
        self._kind: ModalKind = _modal_kind(name)
        # Messages may embed paths or device names: never interpret markup.
        self._message_label = Label(message, id="modal-message", markup=False)
        self._callback = callback or self.app.pop_screen
        self._is_error = self._kind == "error"
        self.add_class(f"-{self._kind}")

    def compose(self) -> ComposeResult:
        icon, title = _KIND_LOOK[self._kind]
        title_label = (
            Label(title, id="modal-error-label", classes="modal-title")
            if self._is_error
            else Label(title, id="modal-title", classes="modal-title")
        )
        self._icon = Label(icon, id="modal-icon")
        self._ok_button = Button("OK", id="ok-button", variant=self._button_variant())
        components: list[Widget] = [
            HorizontalGroup(
                self._icon,
                title_label,
                id="modal-title-row",
            ),
            *self._compose_body(),
            Horizontal(self._ok_button, id="modal-button-container"),
        ]
        self._container = Vertical(*components, id="modal-container")
        yield self._container
        log.info("Modal screen composed")

    def _button_variant(self) -> Literal["primary", "success", "error"]:
        if self._kind == "error":
            return "error"
        if self._kind == "success":
            return "success"
        return "primary"

    def _compose_body(self) -> list[Widget]:
        if self._kind == "help":
            rows, footnote = _parse_shortcuts(self._message)
            if rows:
                return self._shortcut_body(rows, footnote)
        if self._kind == "success" and self._message.startswith(_SAVED_PREFIX):
            self._message_label.update(_SAVED_PREFIX.strip())
            return [
                self._message_label,
                Label(
                    self._message[len(_SAVED_PREFIX) :],
                    id="modal-path",
                    markup=False,
                ),
            ]
        return [self._message_label]

    def _shortcut_body(
        self, rows: list[tuple[str, str]], footnote: str
    ) -> list[Widget]:
        key_width = max(len(key) for key, _ in rows) + 2
        shortcut_rows: list[Widget] = []
        for key, description in rows:
            keycap = Label(key, classes="keycap", markup=False)
            keycap.styles.width = key_width
            shortcut_rows.append(
                HorizontalGroup(
                    keycap,
                    Label("›", classes="shortcut-separator"),
                    Label(description, classes="shortcut-description", markup=False),
                    classes="shortcut-row",
                )
            )
        body: list[Widget] = [VerticalGroup(*shortcut_rows, id="modal-shortcuts")]
        # Keep the full text available on the message label for accessibility/tests.
        self._message_label.display = False
        body.append(self._message_label)
        if footnote:
            body.append(Label(footnote, id="modal-footnote", classes="hint", markup=False))
        return body

    def on_mount(self) -> None:
        self._ok_button.focus()
        if not motion.enabled(self):
            return
        container = self._container
        # Backdrop eases in while the dialog fades in and glides up.
        backdrop = Color.parse(self.app.current_theme.background or "black")
        self.styles.background = backdrop.with_alpha(0.0)

        def restore_stylesheet_backdrop() -> None:
            # Hand control back to the stylesheet so theme switches still apply.
            self.styles.clear_rule("background")

        self.styles.animate(
            "background",
            backdrop.with_alpha(_BACKDROP_ALPHA),
            duration=0.22,
            easing="out_cubic",
            on_complete=restore_stylesheet_backdrop,
        )
        slide_up(container, rows=3, duration=motion.BASE)
        motion.fade_in(container, duration=0.22, on_complete=self._acknowledge)

    def _acknowledge(self) -> None:
        """Success dialogs (file saved) pulse their icon once they are in place."""
        # The animation may complete while the app is tearing the modal down.
        if self._kind == "success" and self._icon.is_mounted:
            motion.flash(
                self._icon,
                self.app.current_theme.success or "green",
            )

    def on_button_pressed(self) -> None:
        self._callback()

    def action_close(self) -> None:
        self._callback()


async def install_and_push_modal(
    app: App[None],
    name: str,
    message: str,
    callback: Callable[[], None] | None = None,
) -> None:
    try:
        app.uninstall_screen(app.get_screen(name))
    except KeyError:
        pass

    modal = Modal(name, message=message, callback=callback)
    app.install_screen(modal, name)
    await app.push_screen(name)


class ConfirmModal(ModalScreen[bool]):
    """Yes/No question. Dismisses with True only on explicit confirmation."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "answer(False)", "Cancel", show=False),
    ]

    def __init__(self, title: str, message: str, confirm_label: str = "Confirm") -> None:
        super().__init__(name="confirm-modal")
        self._title = title
        self._message = message
        self._confirm_label = confirm_label
        self.add_class("-info")

    def compose(self) -> ComposeResult:
        yield Vertical(
            HorizontalGroup(
                Label("?", id="modal-icon"),
                Label(self._title, id="modal-title", classes="modal-title", markup=False),
                id="modal-title-row",
            ),
            Label(self._message, id="modal-message", markup=False),
            Horizontal(
                Button("Cancel", id="cancel-button", variant="default"),
                Button(self._confirm_label, id="confirm-button", variant="warning"),
                id="modal-button-container",
            ),
            id="modal-container",
        )

    def on_mount(self) -> None:
        self.query_one("#cancel-button", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "confirm-button")

    def action_answer(self, answer: bool) -> None:
        self.dismiss(answer)
