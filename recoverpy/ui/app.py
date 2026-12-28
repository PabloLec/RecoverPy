"""RecoverPy Textual application: presentation only.

All work is owned by the application controller. One App-level timer polls
it (never blocking) and hands the immutable snapshot to every screen of the
stack; screens send commands back to the controller. Quitting asks the
controller to shut down and exits only once every owned worker returned.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from typing import Any, ClassVar

from textual.app import App
from textual.binding import Binding, BindingType
from textual.screen import Screen

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.application.models import EnvironmentAdvice, SourcePhase
from recoverpy.lib.export.models import SaveOutcome
from recoverpy.lib.search.models import Encoding, Hit, SearchTerms
from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.text.text_processing import printable_label
from recoverpy.log.logger import log
from recoverpy.ui.css import get_css
from recoverpy.ui.screens.modal import ConfirmModal, HelpModal
from recoverpy.ui.screens.screen_params import ParamsScreen
from recoverpy.ui.screens.screen_result import ResultScreen
from recoverpy.ui.screens.screen_save import SaveScreen, outcome_dialog
from recoverpy.ui.screens.screen_search import SearchScreen
from recoverpy.ui.theme import DEFAULT_THEME, LAYOUT, THEMES

POLL_INTERVAL = 0.05
_SLOW_QUIT_SECONDS = 1.0  # a normal exit is faster and needs no message
FATAL_ERROR_MESSAGE = (
    "RecoverPy stopped after an unexpected internal error. "
    "No details are printed to protect the data being recovered."
)
NOT_ELEVATED_NOTE = "administrator rights needed"
MACOS_PRIVACY_HINT = (
    "On macOS, privacy settings may also refuse it: the app running RecoverPy "
    "(Terminal, iTerm...) may need Full Disk Access in System Settings > "
    "Privacy & Security."
)
NO_RAW_DEVICES_NOTE = "not available on this system"


class RecoverpyApp(App[None]):
    TITLE = "RecoverPy"
    CSS_PATH = get_css()  # type: ignore[assignment]
    HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (80, "-compact"), (100, "-wide")]  # noqa: RUF012
    VERTICAL_BREAKPOINTS = [(0, "-short"), (24, "-low"), (34, "-tall")]  # noqa: RUF012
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
        self._announced: SaveOutcome | None = None
        self._end_signal: int | None = None
        self.save_folder: str | None = None
        self.trail: tuple[str, ...] = ()
        self.searched: re.Pattern[str] | None = None

    def get_theme_variable_defaults(self) -> dict[str, str]:
        return LAYOUT

    async def on_mount(self) -> None:
        await self.push_screen(
            ParamsScreen(
                initial_image=self._initial_image, device_note=self._device_note(), name="params"
            )
        )
        self.controller.refresh_sources()
        self.set_interval(POLL_INTERVAL, self._poll)

    def _device_note(self) -> str:
        """Why devices may not be readable; it never blocks the application."""
        if self._advice is None:
            return ""
        if not self._advice.raw_devices_supported:
            return NO_RAW_DEVICES_NOTE
        return NOT_ELEVATED_NOTE if self._advice.elevated is False else ""

    def _open_error_message(self, error: StorageError) -> str:
        """A refused open on macOS may be TCC as well as POSIX: say so, never
        as a certainty and never as a fix for encryption (§9.4)."""
        message = error.user_message
        advice = self._advice
        if error.kind is ErrorKind.ACCESS_DENIED and advice is not None and advice.platform == "darwin":
            return f"{message} {MACOS_PRIVACY_HINT}"
        return message

    @property
    def _background_screens(self) -> list[Screen[Any]]:
        """The screens seen through the current one.

        Textual always counts the one just below, even under an opaque screen:
        each of its updates then repaints the whole terminal.
        """
        stack = self._screen_stack
        if stack and stack[-1].styles.background.a == 1:
            return []
        return super()._background_screens  # pyright: ignore[reportUnknownVariableType]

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
            await self._announce(snapshot.save_outcome)
            if self._end_signal is not None and not self._quitting:
                self._begin_quit()
            if self._quitting and self.controller.idle:
                self.exit(return_code=128 + self._end_signal if self._end_signal else 0)
        finally:
            self._polling = False

    async def _announce(self, outcome: SaveOutcome | None) -> None:
        """Tell the end of a save, once, wherever the user has gone meanwhile."""
        if outcome is None or outcome is self._announced:
            return
        self._announced = outcome
        log.info("save - Outcome: %s", outcome.kind.name)
        for screen in self.screen_stack:
            if isinstance(screen, SaveScreen):
                await screen.show_outcome(outcome)
                return
        await self.push_screen(outcome_dialog(outcome))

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
        self._remember(label, message.terms)
        screen = SearchScreen(name="search")
        await self.push_screen(screen)
        screen.begin(message.terms)

    def _remember(self, source: str, terms: SearchTerms) -> None:
        lines = [line for line in terms.text.strip().splitlines() if line]
        query = " ⏎ ".join(lines)
        if terms.encoding is not Encoding.UTF8:
            query = f"{query} ({terms.encoding.value})"
        if terms.ignore_case:
            query = f"{query} (any case)"
        self.trail = (source, query)
        # Bytes given in hexadecimal are not what the results show.
        self.searched = None
        if terms.encoding is not Encoding.HEX:
            flags = re.IGNORECASE if terms.ignore_case else 0
            self.searched = re.compile(re.escape(printable_label(lines[0])), flags)

    async def open_result(self, hit: Hit) -> None:
        screen = ResultScreen(name="result")
        await self.push_screen(screen)
        screen.open_hit(hit)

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
                    "The selected blocks will be lost.",
                    "Quit",
                ),
                answered,
            )
            return
        self._begin_quit()

    def end_from_signal(self, number: int) -> None:
        """Quit at the next poll, without a question: nothing else is safe to do
        in a signal handler, which runs in the middle of anything."""
        self._end_signal = number

    def _begin_quit(self) -> None:
        self._quitting = True
        self.controller.shutdown()
        self.set_timer(_SLOW_QUIT_SECONDS, self._explain_slow_quit)

    def _explain_slow_quit(self) -> None:
        if not self.controller.idle:
            self.notify("Finishing the current read…", timeout=30)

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
    def _shortcuts(self) -> list[tuple[str, str]]:
        """The shown bindings that apply now, in the order of the footer."""
        rows = [
            (self.get_key_display(active.binding), active.binding.description)
            for active in self.screen.active_bindings.values()
            if active.binding.show and active.binding.description
        ]
        return list(dict.fromkeys(rows))  # an action with two keys has one row

    async def action_show_keyboard_help(self) -> None:
        if not isinstance(self.screen, HelpModal):
            await self.push_screen(HelpModal("keyboard-help-modal", self._shortcuts()))
