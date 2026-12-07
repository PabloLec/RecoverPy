"""Screen displaying search results."""

from __future__ import annotations

from asyncio import Task, create_task
from collections import deque
from math import ceil
from time import monotonic
from typing import ClassVar, Final

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.color import Color
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import Screen
from textual.timer import Timer
from textual.widgets import (
    Button,
    Digits,
    Footer,
    Header,
    Label,
    ProgressBar,
    Sparkline,
)

from recoverpy.lib.search.search_engine import SearchEngine
from recoverpy.lib.storage.block_device_metadata import DeviceIOError
from recoverpy.log.logger import error_tag, log
from recoverpy.models.search_result import SearchResult
from recoverpy.ui import motion
from recoverpy.ui.theme import brand_gradient
from recoverpy.ui.widgets.search_result_list import SearchResultList
from recoverpy.ui.widgets.search_status_pulse import SearchStatusPulse

_PROGRESS_TICK_SECONDS: Final = 0.1
_TICKS_PER_SECOND: Final = 10
# Rolling window of 0.1s samples shown by the sparkline (12 seconds).
_THROUGHPUT_WINDOW: Final = 120
# Fraction of the remaining gap the big counter covers on every tick.
_COUNTER_EASING: Final = 0.35

# Status label text (kept verbatim, tests rely on it) -> visual state.
_STATUS_STATES: Final[dict[str, str]] = {
    "Waiting...": "waiting",
    "Searching...": "searching",
    "Paused": "paused",
    "Completed": "completed",
    "Failed": "failed",
}
_BADGE_VARIANTS: Final[dict[str, str]] = {
    "searching": "-primary",
    "paused": "-warning",
    "completed": "-success",
    "failed": "-error",
}


def _format_elapsed(seconds: float) -> str:
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


class SearchScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("o", "open_result", "Open result"),
        Binding("p", "toggle_pause", "Pause/resume"),
        Binding("q", "exit_screen", "Exit"),
    ]
    # Responsive classes set on the screen: -narrow/-wide and -short/-tall.
    HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (90, "-wide")]  # noqa: RUF012
    VERTICAL_BREAKPOINTS = [(0, "-short"), (30, "-tall")]  # noqa: RUF012

    class Start(Message):
        def __init__(self, searched_string: str, selected_partition: str) -> None:
            super().__init__()
            self.searched_string = searched_string
            self.selected_partition = selected_partition

    class Open(Message):
        def __init__(self, inode: int, block_size: int, partition: str) -> None:
            super().__init__()
            self.inode = inode
            self.block_size = block_size
            self.partition = partition

    def __init__(self, *args, **kwargs) -> None:  # type: ignore
        self._progress_timer: Timer | None = None
        self._consumer_task: Task[None] | None = None
        self._search_error_notified = False
        self._completion_notified = False
        self._search_started_at: float | None = None
        self._search_finished_at: float | None = None
        self._last_result_count = 0
        self._displayed_count = 0
        self._throughput: deque[float] = deque(
            [0.0] * _THROUGHPUT_WINDOW, maxlen=_THROUGHPUT_WINDOW
        )
        super().__init__(*args, **kwargs)

    def compose(self) -> ComposeResult:
        self._search_result_list = SearchResultList()
        self._search_status_label = Label(
            "Waiting...", id="search-status", classes="badge", markup=False
        )
        self._status_pulse = SearchStatusPulse(id="search-pulse")
        self._result_count_label = Digits("0", id="result-count")
        self._progress_bar = ProgressBar(
            total=100,
            show_eta=False,
            show_percentage=False,
            gradient=brand_gradient(),
            id="search-progress-bar",
        )
        self._progress_label = Label("0.00%", id="progress")
        self._throughput_sparkline = Sparkline(
            [0.0], summary_function=max, id="search-throughput"
        )
        self._throughput_label = Label("0/s", id="search-rate")
        self._elapsed_label = Label("00:00", id="search-elapsed", classes="search-value")
        self._query_label = Label(
            "-", id="search-query", classes="search-value", markup=False
        )
        self._partition_label = Label(
            "-", id="search-partition", classes="search-value", markup=False
        )
        self._empty_hint = Label(
            "Scanning… matches will appear here.",
            id="search-empty-hint",
            classes="hint",
        )
        self._open_button = Button(
            label="Open", id="open-button", disabled=True, variant="primary"
        )
        self._pause_button = Button(
            label="Pause", id="pause-button", disabled=True, variant="default"
        )

        results_card = Vertical(
            self._empty_hint,
            self._search_result_list,
            id="search-results-card",
            classes="card",
        )
        results_card.border_title = "Results"
        results_card.border_subtitle = "0 found"
        self._results_card = results_card

        stats_panel = Vertical(
            Horizontal(
                self._status_pulse,
                self._search_status_label,
                id="search-status-row",
            ),
            self._result_count_label,
            Label("results found", id="search-count-caption", classes="muted"),
            Horizontal(
                self._progress_bar,
                self._progress_label,
                id="search-progress-row",
            ),
            Horizontal(
                Label("Throughput", classes="search-key"),
                self._throughput_label,
                id="search-throughput-row",
            ),
            self._throughput_sparkline,
            Horizontal(
                Label("Query", classes="search-key"),
                self._query_label,
                classes="search-meta-row",
                id="search-meta-first",
            ),
            Horizontal(
                Label("Device", classes="search-key"),
                self._partition_label,
                classes="search-meta-row",
            ),
            Horizontal(
                Label("Elapsed", classes="search-key"),
                self._elapsed_label,
                classes="search-meta-row",
            ),
            id="search-stats-panel",
            classes="card -waiting",
        )
        stats_panel.border_title = "Live scan"
        self._stats_panel = stats_panel

        yield Header(show_clock=True, icon="◆")
        yield Horizontal(results_card, stats_panel, id="search-body")
        yield Horizontal(
            self._open_button,
            self._pause_button,
            Button("Exit", id="exit-button", variant="error"),
            id="search-actions",
            classes="action-bar",
        )
        yield Footer()
        log.debug("search - Search screen composed")

    def on_mount(self) -> None:
        # Gentle cascade of the two cards.
        motion.stagger_in(
            (self._results_card, self._stats_panel), step=0.12, duration=motion.BASE
        )

    def on_screen_suspend(self) -> None:
        # Nothing on this screen is visible: freeze UI timers until it resumes.
        if self._progress_timer:
            self._progress_timer.pause()
        self._status_pulse.pause()

    def on_screen_resume(self) -> None:
        if self._progress_timer:
            self._progress_timer.resume()
        self._status_pulse.resume()

    async def on_search_screen_start(self, message: Start) -> None:
        self._search_error_notified = False
        self._completion_notified = False
        try:
            self.search_engine = SearchEngine(
                message.selected_partition, message.searched_string
            )
        except DeviceIOError as error:
            log.error("search - Cannot start search: %s", error_tag(error))
            self.notify(error.user_message, severity="error")
            self.app.pop_screen()
            return
        self._prepare_dashboard()
        self._set_status("Searching...")
        self._pause_button.disabled = False
        self._pause_button.label = "Pause"
        self.set_focus(self._search_result_list)
        await self._start_search_engine()

    def _prepare_dashboard(self) -> None:
        params = self.search_engine.search_params
        searched_lines = params.searched_lines
        self._search_result_list.highlight = searched_lines[0] if searched_lines else ""
        query = " ⏎ ".join(searched_lines) or params.search_string
        self._query_label.update(query)
        self._query_label.tooltip = params.search_string
        self._partition_label.update(params.partition)
        self._search_started_at = monotonic()
        self._search_finished_at = None
        self._last_result_count = 0
        self._displayed_count = 0
        self._throughput.extend([0.0] * _THROUGHPUT_WINDOW)

    async def _start_search_engine(self) -> None:
        await self.search_engine.start_search()
        # UI consumes formatted results asynchronously while scan workers run
        # in background threads managed by SearchEngine.
        self._consumer_task = create_task(
            self._search_result_list.start_consumer(
                self.search_engine.formatted_results_queue
            )
        )
        self._progress_timer = self.set_interval(
            _PROGRESS_TICK_SECONDS, self._update_progress_labels
        )

    def _update_progress_labels(self) -> None:
        if self.search_engine.search_progress.error_message:
            self._set_status("Failed")
            if not self._search_error_notified:
                self._search_error_notified = True
                self.notify(
                    self.search_engine.search_progress.error_message,
                    severity="error",
                )
            if self._progress_timer:
                self._progress_timer.stop()
                self._progress_timer = None

        self._tick_counter(
            self.search_engine.search_progress.result_count,
            final=int(self.search_engine.search_progress.progress_percent) >= 100,
        )
        self._progress_label.update(
            f"{self.search_engine.search_progress.progress_percent:.2f}%"
        )
        if self.search_engine.is_paused():
            self._set_status("Paused")
        elif int(self.search_engine.search_progress.progress_percent) < 100:
            self._set_status("Searching...")
        if int(self.search_engine.search_progress.progress_percent) >= 100:
            self._set_status("Completed")
            self._pause_button.disabled = True
            if self._progress_timer:
                self._progress_timer.stop()
                self._progress_timer = None
        self._update_dashboard()

    def _update_dashboard(self) -> None:
        """Refresh the visual-only widgets of the stats panel."""
        progress = self.search_engine.search_progress
        result_count = progress.result_count
        finished = int(progress.progress_percent) >= 100

        if progress.progress_percent <= 0 and not finished:
            # No byte offset reported yet: show the animated indeterminate bar.
            if self._progress_bar.total is not None:
                self._progress_bar.update(total=None)
        else:
            self._progress_bar.update(
                total=100, progress=min(100.0, progress.progress_percent)
            )
        self._results_card.border_subtitle = f"{result_count:,} found"
        self._empty_hint.display = not self._search_result_list.search_results
        if progress.error_message:
            self._empty_hint.update("The scan stopped before finding any match.")
        elif finished and result_count == 0:
            self._empty_hint.update("No matches found on this partition.")

        if not self.search_engine.is_paused():
            self._throughput.append(float(result_count - self._last_result_count))
            self._last_result_count = result_count
            self._throughput_sparkline.data = list(self._throughput)
        last_second = list(self._throughput)[-_TICKS_PER_SECOND:]
        rate = sum(last_second) * _TICKS_PER_SECOND / max(1, len(last_second))
        self._throughput_label.update(f"{rate:,.0f}/s")

        if self._search_started_at is not None:
            if finished and self._search_finished_at is None:
                self._search_finished_at = monotonic()
            end = self._search_finished_at or monotonic()
            self._elapsed_label.update(
                _format_elapsed(end - self._search_started_at)
            )

        if finished and not self._completion_notified:
            self._completion_notified = True
            self._flash_status_badge("error" if progress.error_message else "success")
            if not progress.error_message:
                noun = "result" if result_count == 1 else "results"
                self.notify(
                    f"Search completed — {result_count:,} {noun}",
                    title="Scan finished",
                    severity="information",
                )

    def _tick_counter(self, target: int, *, final: bool) -> None:
        """Ease the big counter toward the real result count (tick-up effect)."""
        shown = self._displayed_count
        if final or target <= shown or not motion.enabled(self):
            shown = target
        else:
            shown += max(1, ceil((target - shown) * _COUNTER_EASING))
        self._displayed_count = shown
        self._result_count_label.update(str(shown))

    def _flash_status_badge(self, variable: str) -> None:
        # Flash the badge chip (a leaf widget): flashing a container would leave
        # stale backgrounds on its transparent children while it animates.
        color = self.app.theme_variables.get(variable)
        if color:
            motion.flash(
                self._search_status_label,
                Color.parse(color).with_alpha(0.75),
                duration=0.6,
            )

    def _set_status(self, status: str) -> None:
        self._search_status_label.update(status)
        if not self.is_mounted:
            return
        state = _STATUS_STATES.get(status, "waiting")
        for variant in _BADGE_VARIANTS.values():
            self._search_status_label.remove_class(variant)
        if state in _BADGE_VARIANTS:
            self._search_status_label.add_class(_BADGE_VARIANTS[state])
        for name in _STATUS_STATES.values():
            self._stats_panel.set_class(name == state, f"-{name}")
        self._status_pulse.set_state(state)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        actions = {
            "exit-button": self._handle_exit_button,
            "open-button": self._handle_open_button,
            "pause-button": self._handle_pause_button,
        }

        button_id = event.button.id
        if button_id in actions:
            await actions[button_id]()

    async def _handle_exit_button(self) -> None:
        log.info("search - User clicked exit button")
        self.search_engine.stop_search()
        # Leave through the app so the process exit code comes from main().
        self.app.exit()

    async def _handle_open_button(self) -> None:
        log.info("search - User clicked open button")
        selected_search_result = self._get_selected_search_result()
        log.info(f"search - Opening inode {selected_search_result.inode}")
        self.app.post_message(
            self.Open(
                selected_search_result.inode,
                self.search_engine.search_params.block_size,
                self.search_engine.search_params.partition,
            )
        )

    async def _handle_pause_button(self) -> None:
        if self.search_engine.is_paused():
            self.search_engine.resume_search()
            self._pause_button.label = "Pause"
            self._set_status("Searching...")
        else:
            self.search_engine.pause_search()
            self._pause_button.label = "Resume"
            self._set_status("Paused")

    def _get_selected_search_result(self) -> SearchResult:
        return self._search_result_list.search_results[
            self._search_result_list.get_index()
        ]

    async def on_list_view_highlighted(self) -> None:
        self._open_button.disabled = False

    def on_unmount(self) -> None:
        if self._progress_timer:
            self._progress_timer.stop()
            self._progress_timer = None
        if self._consumer_task:
            self._consumer_task.cancel()
            self._consumer_task = None
        if hasattr(self, "search_engine"):
            self.search_engine.stop_search()

    async def action_open_result(self) -> None:
        await self._handle_open_button()

    async def action_exit_screen(self) -> None:
        await self._handle_exit_button()

    async def action_toggle_pause(self) -> None:
        if hasattr(self, "search_engine"):
            await self._handle_pause_button()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "open_result" and self._open_button.disabled:
            return None
        if action == "toggle_pause" and (
            not hasattr(self, "search_engine") or self._pause_button.disabled
        ):
            return None
        return True
