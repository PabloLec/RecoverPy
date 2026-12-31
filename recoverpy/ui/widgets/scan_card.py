"""The state of a scan: progress, results found, map of the disk and figures."""

from __future__ import annotations

from time import monotonic
from typing import Final

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Label, ProgressBar

from recoverpy.lib.search.models import RunSnapshot, ScanState
from recoverpy.ui import motion
from recoverpy.ui.formatting import format_duration, format_size, plural
from recoverpy.ui.widgets.disk_map import DiskMap
from recoverpy.ui.widgets.dots import DotCount
from recoverpy.ui.widgets.live_label import LiveLabel
from recoverpy.ui.widgets.rounded import Card
from recoverpy.ui.widgets.search_status_pulse import SearchStatusPulse

# Scan state -> (label, visual state).
_STATUS: Final[dict[ScanState, tuple[str, str]]] = {
    ScanState.RUNNING: ("Searching", "searching"),
    ScanState.PAUSING: ("Pausing", "paused"),
    ScanState.PAUSED: ("Paused", "paused"),
    ScanState.PAUSED_LIMIT: ("Paused", "paused"),
    ScanState.CANCELLING: ("Stopping", "paused"),
    ScanState.COMPLETED: ("Completed", "completed"),
    ScanState.COMPLETED_WITH_GAPS: ("Completed with gaps", "paused"),
    ScanState.CANCELLED: ("Stopped", "paused"),
    ScanState.FAILED: ("Failed", "failed"),
}


class Fact(Horizontal):
    """A name and its value, on one line."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self._label = name
        self._value = LiveLabel("", classes="fact-value")

    def compose(self) -> ComposeResult:
        yield Label(self._label, classes="fact-name")
        yield self._value

    def show(self, value: str) -> None:
        self._value.update(value, layout=False)  # its width does not depend on it


class ScanCard(Card):
    def __init__(self) -> None:
        super().__init__(title="Scan", id="scan-card")
        self._pulse = SearchStatusPulse(id="search-pulse")
        self._status = LiveLabel("Opening", id="search-status", markup=False)
        self._percent = LiveLabel("0%", id="search-progress")
        self._bar = ProgressBar(
            total=100, show_eta=False, show_percentage=False, id="search-progress-bar"
        )
        # What the user must know about the scan; it stays on the screen.
        self._notice = LiveLabel("", id="search-notice", markup=False)
        self._count = DotCount(id="search-count")
        self._count_noun = LiveLabel("results", id="search-count-noun")
        self._map = DiskMap(id="disk-map")
        self._read = Fact("Read")
        self._speed = Fact("Speed")
        self._elapsed = Fact("Elapsed")
        self._left = Fact("Left")
        self._progress = 0
        self._started_at = 0.0
        self._finished_at: float | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="search-state"):
            yield self._pulse
            yield self._status
            yield self._percent
        yield self._bar
        yield self._notice
        with Horizontal(id="search-count-row"):
            yield self._count
            yield self._count_noun
        yield self._map
        yield self._read
        yield self._speed
        yield self._elapsed
        yield self._left

    def on_mount(self) -> None:
        self.show_notice("")

    # ------------------------------------------------------------------- state
    def reset(self) -> None:
        """A source is being opened for a new scan."""
        self._map.clear()
        self.show_notice("")
        self._status.update("Opening")
        self._pulse.set_state("waiting")

    def start(self) -> None:
        self._started_at = monotonic()
        self._finished_at = None

    def show(self, run: RunSnapshot, found: list[int]) -> None:
        """Show the scan; `found` holds the offsets of the new results."""
        label, visual = _STATUS[run.state]
        self._status.update(label, layout=False)
        self._pulse.set_state(visual)
        self._percent.update(f"{run.progress}%", layout=False)
        self._show_progress(run.progress)
        self._count.show(run.counters.admitted)
        self._count_noun.update("result" if run.counters.admitted == 1 else "results")
        gaps = run.unreadable.gaps if run.unreadable is not None else ()
        self._map.show(
            read=run.frontier,
            size=run.size,
            found=found,
            unreadable=[(gap.start, gap.end) for gap in gaps],
            reading=run.state is ScanState.RUNNING,
        )
        self._show_facts(run)
        self._explain(run)

    def _show_progress(self, progress: int) -> None:
        if progress == self._progress:
            return  # animating to the same value again would never end
        forward, self._progress = progress > self._progress, progress
        if forward:
            self._bar.animate(
                "progress", float(progress), duration=motion.BASE, easing=motion.EASE_OUT
            )
        else:
            self._bar.update(progress=progress)

    def _show_facts(self, run: RunSnapshot) -> None:
        over = run.state.terminal
        if over and self._finished_at is None:
            self._finished_at = monotonic()
        elapsed = (self._finished_at or monotonic()) - self._started_at
        speed = run.frontier / elapsed if elapsed > 0 else 0.0
        self._read.show(f"{format_size(run.frontier)} of {format_size(run.size)}")
        self._speed.show(f"{format_size(int(speed))}/s")
        self._elapsed.show(format_duration(elapsed))
        self._left.visible = not over  # its line stays: the map must not move
        self._left.show(format_duration((run.size - run.frontier) / speed) if speed else "—")

    def _explain(self, run: RunSnapshot) -> None:
        if run.state is ScanState.FAILED:
            self.show_notice(run.error.user_message if run.error else "The scan failed.", error=True)
        elif run.state is ScanState.PAUSED_LIMIT:
            self.show_notice("Too many results to keep more.")
        elif run.unreadable is not None and run.unreadable.gaps:
            self.show_notice(
                f"{run.unreadable.unreadable_bytes:,} bytes could not be read, "
                f"in {plural(len(run.unreadable.gaps), 'place')}."
            )
        else:
            self.show_notice("")

    def show_notice(self, text: str, *, error: bool = False) -> None:
        self._notice.update(text)
        self._notice.display = bool(text)
        self._notice.set_class(error, "-error")

    @property
    def status(self) -> str:
        return str(self._status.render())

    @property
    def notice(self) -> str:
        return str(self._notice.render())

    def pause_animation(self) -> None:
        self._pulse.pause()

    def resume_animation(self) -> None:
        self._pulse.resume()
