"""Status glyph next to the search badge: an animated spinner while searching."""

from __future__ import annotations

from typing import Final

from textual.timer import Timer
from textual.widgets import Static

from recoverpy.ui import motion

_GLYPHS: Final[dict[str, str]] = {
    "searching": "●",
    "paused": "■",
    "completed": "●",
    "failed": "●",
    "waiting": "○",
}
# Braille spinner: compact, smooth and universally available in terminal fonts.
_SPINNER_FRAMES: Final = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
_SPINNER_INTERVAL_SECONDS: Final = 0.08


class SearchStatusPulse(Static):
    """Colored glyph mirroring the search state; spins while searching."""

    def __init__(self, *, id: str | None = None, classes: str | None = None) -> None:
        super().__init__(_GLYPHS["waiting"], markup=False, id=id, classes=classes)
        self.add_class("-waiting")
        self._spinner_timer: Timer | None = None
        self._frame = 0
        self._state = "waiting"

    @property
    def state(self) -> str:
        return self._state

    def set_state(self, state: str) -> None:
        if state not in _GLYPHS or state == self._state:
            return
        self._state = state
        for name in _GLYPHS:
            self.set_class(name == state, f"-{name}")
        self.update(_GLYPHS[state])
        if state == "searching":
            self.resume()
        else:
            self._stop_spinner()

    def pause(self) -> None:
        """Freeze the spinner (e.g. while the screen is suspended)."""
        if self._spinner_timer is not None:
            self._spinner_timer.pause()

    def resume(self) -> None:
        """Start or resume the spinner if the search is running."""
        if self._state != "searching" or not motion.enabled(self):
            return
        if self._spinner_timer is None:
            self._spinner_timer = self.set_interval(
                _SPINNER_INTERVAL_SECONDS, self._next_frame
            )
        else:
            self._spinner_timer.resume()

    def on_unmount(self) -> None:
        self._stop_spinner()

    def _stop_spinner(self) -> None:
        if self._spinner_timer is not None:
            self._spinner_timer.stop()
            self._spinner_timer = None

    def _next_frame(self) -> None:
        self._frame = (self._frame + 1) % len(_SPINNER_FRAMES)
        # One cell for another: laying the whole screen out again is for nothing.
        self.update(_SPINNER_FRAMES[self._frame], layout=False)
