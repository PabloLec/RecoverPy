"""RecoverPy Textual application: presentation only.

All work is owned by the application controller. One App-level timer polls
it (never blocking) and hands the immutable snapshot to every screen of the
stack; screens send commands back to the controller. Quitting asks the
controller to shut down and exits only once every owned worker returned.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any, ClassVar

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.widgets import Footer

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.application.models import EnvironmentAdvice, SourcePhase
from recoverpy.lib.search.models import Hit
from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.log.logger import log
from recoverpy.ui.css import get_css
from recoverpy.ui.screens.modal import ConfirmModal, install_and_push_modal
from recoverpy.ui.screens.screen_params import ParamsScreen
from recoverpy.ui.screens.screen_result import ResultScreen
from recoverpy.ui.screens.screen_save import SaveScreen
from recoverpy.ui.screens.screen_search import SearchScreen
from recoverpy.ui.theme import DEFAULT_THEME, THEMES

POLL_INTERVAL = 0.05
FATAL_ERROR_MESSAGE = (
    "RecoverPy stopped after an unexpected internal error. "
    "No details are printed to protect the data being recovered."
)
NOT_ELEVATED_MESSAGE = (
    "Not running with administrator rights: devices may be unreadable. "
    "Disk images work without them."
)
MACOS_PRIVACY_HINT = (
    "On macOS, privacy settings may also refuse it: the app running RecoverPy "
    "(Terminal, iTerm...) may need Full Disk Access in System Settings > "
    "Privacy & Security."
)
NO_RAW_DEVICES_MESSAGE = (
    "Reading devices directly is not available on this system yet. "
    "You can search disk image files."
)


class RecoverpyApp(App[None]):
    TITLE = "RecoverPy"
    SUB_TITLE = "Recover overwritten or deleted data"
    CSS_PATH = get_css()  # type: ignore[assignment]
    BINDINGS: ClassVar[list[BindingType]] = [
        # "?" stays typable in text fields (it may be searched); F1 works everywhere.
        Binding("question_mark", "show_keyboard_help", "Help", key_display="?"),
        Binding("f1", "show_keyboard_help", "Help", show=False, priority=True),
        Binding("ctrl+q", "quit", "Quit"),
    ]

    def __init__(
        self,
        controller: Controller,
        *args: Any,
        advice: EnvironmentAdvice | None = None,
        initial_image: str | None = None,
        places: Callable[[], list[str]] = list,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        for theme in THEMES:
            self.register_theme(theme)
        self.theme = DEFAULT_THEME
        self.controller = controller
        self.places = places
        self._advice = advice
        self._initial_image = initial_image
        self._quitting = False
        self._polling = False
        self._source_label = ""

    def compose(self) -> ComposeResult:
        yield Footer()

    async def on_mount(self) -> None:
        await self.push_screen(ParamsScreen(initial_image=self._initial_image, name="params"))
        self.controller.refresh_sources()
        self.set_interval(POLL_INTERVAL, self._poll)
        self._show_environment_advice()
        self.notify("Press F1 for keyboard help", title="Tip", timeout=5)

    def _show_environment_advice(self) -> None:
        """Informative notices only: they never block the application."""
        advice = self._advice
        if advice is None:
            return
        if not advice.raw_devices_supported:
            self.notify(NO_RAW_DEVICES_MESSAGE, title="Disk images only", timeout=8)
        elif advice.elevated is False:
            self.notify(NOT_ELEVATED_MESSAGE, title="Limited access", severity="warning", timeout=8)

    def _open_error_message(self, error: StorageError) -> str:
        """A refused open on macOS may be TCC as well as POSIX: say so, never
        as a certainty and never as a fix for encryption (§9.4)."""
        message = error.user_message
        advice = self._advice
        if error.kind is ErrorKind.ACCESS_DENIED and advice is not None and advice.platform == "darwin":
            return f"{message} {MACOS_PRIVACY_HINT}"
        return message

    def on_unmount(self) -> None:
        # Leaving the app (any route) asks every owned worker to stop.
        self.controller.shutdown()

    # -------------------------------------------------------------------- poll
    async def _poll(self) -> None:
        if self._polling:
            return
        self._polling = True
        try:
            snapshot = self.controller.poll()
            for screen in list(self.screen_stack):
                apply = getattr(screen, "apply_snapshot", None)
                if apply is not None and screen.is_mounted:
                    await apply(snapshot)
            if self._quitting and self.controller.idle:
                self.exit()
        finally:
            self._polling = False

    # -------------------------------------------------------------- navigation
    async def on_params_screen_start_requested(self, message: ParamsScreen.StartRequested) -> None:
        controller = self.controller
        if message.image_path is not None:
            started = controller.open_image(message.image_path)
            label = os.path.basename(message.image_path.rstrip("/\\")) or message.image_path
        elif message.descriptor is not None:
            started = controller.open_source(message.descriptor)
            label = message.descriptor.label
        else:
            return
        if not started:
            snapshot = controller.poll()
            if snapshot.phase is SourcePhase.FAILED and snapshot.open_error is not None:
                self.notify(self._open_error_message(snapshot.open_error), severity="error")
                controller.close_source()
            else:
                self.notify("The previous source is still closing.", severity="warning")
            return
        log.info("app - Search requested")
        self._source_label = label
        screen = SearchScreen(name="search")
        await self.push_screen(screen)
        screen.begin(message.text, label, encoding=message.encoding)

    async def open_result(self, hit: Hit) -> None:
        screen = ResultScreen(name="result")
        await self.push_screen(screen)
        screen.open_hit(hit, self._source_label)

    async def open_save(self) -> None:
        await self.push_screen(SaveScreen(name="save"))

    # -------------------------------------------------------------------- quit
    async def action_quit(self) -> None:
        if self._quitting:
            return
        if self.controller.has_unsaved_selection:

            def answered(confirmed: bool | None) -> None:
                if confirmed:
                    self._begin_quit()

            await self.push_screen(
                ConfirmModal(
                    "Quit without saving?",
                    "Blocks added to the selection have not been saved and will be lost.",
                    "Quit",
                ),
                answered,
            )
            return
        self._begin_quit()

    def _begin_quit(self) -> None:
        self._quitting = True
        self.controller.shutdown()
        if not self.controller.idle:
            self.notify("Waiting for the system to finish the current operation…", timeout=30)

    def _handle_exception(self, error: Exception) -> None:
        """Fatal error boundary (V8-A15).

        Textual 8.2.8 renders unexpected exceptions with a Rich traceback that
        shows local variables, which may hold recovered data or searched text.
        Exit with a fixed message and a non-zero code instead. This overrides
        a private hook of the pinned Textual version: re-check it whenever
        Textual is upgraded (tests/unit/test_fatal_error.py). The exception is
        still recorded so `run_test` re-raises it in tests. Owned workers are
        asked to stop here; the CLI supervisor waits for them.
        """
        if self._exception is None:
            self._exception = error
            self._exception_event.set()
        log.critical("app - Unexpected internal error: %s", type(error).__name__)
        try:
            self.controller.shutdown()
        finally:
            self.exit(return_code=1, message=FATAL_ERROR_MESSAGE)

    # -------------------------------------------------------------------- help
    def _get_keyboard_help_message(self) -> str:
        hidden_keys = {"left", "right", "up", "down"}
        lines: list[str] = []
        for active_binding in self.active_bindings.values():
            binding = active_binding.binding
            if not binding.show or not binding.description or binding.key in hidden_keys:
                continue
            lines.append(f"{binding.key_display or binding.key}: {binding.description}")
        if not lines:
            return "No keyboard shortcuts available."
        return "Available shortcuts:\n" + "\n".join(sorted(set(lines), key=str.lower))

    async def action_show_keyboard_help(self) -> None:
        if self.screen.name == "keyboard-help-modal":
            return
        await install_and_push_modal(
            self,
            name="keyboard-help-modal",
            message=self._get_keyboard_help_message()
            + "\n\nTip: Use Tab / Shift+Tab to move focus.",
        )
