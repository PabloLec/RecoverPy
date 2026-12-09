"""Search screen: live scan state and paged results (driven by snapshots)."""

from __future__ import annotations

from collections import deque
from math import ceil
from time import monotonic
from typing import ClassVar, Final

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.color import Color
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import (
    Button,
    Digits,
    Footer,
    Header,
    Label,
    ProgressBar,
    Sparkline,
)

from recoverpy.lib.application.models import ControllerSnapshot, SourcePhase
from recoverpy.lib.search.models import MAX_PAGE_SIZE, Encoding, RunSnapshot, ScanState
from recoverpy.lib.text.text_processing import TextForm, printable_label
from recoverpy.log.logger import log
from recoverpy.ui import motion
from recoverpy.ui.host import Host, host, sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.theme import brand_gradient
from recoverpy.ui.widgets.search_result_list import SearchResultList
from recoverpy.ui.widgets.search_status_pulse import SearchStatusPulse

_TICKS_PER_SECOND: Final = 10
_THROUGHPUT_WINDOW: Final = 120
_COUNTER_EASING: Final = 0.35

# Scan state -> (status label, visual state).
_STATUS: Final[dict[ScanState, tuple[str, str]]] = {
    ScanState.RUNNING: ("Searching...", "searching"),
    ScanState.PAUSING: ("Pausing...", "paused"),
    ScanState.PAUSED: ("Paused", "paused"),
    ScanState.PAUSED_LIMIT: ("Paused: result limit", "paused"),
    ScanState.CANCELLING: ("Stopping...", "paused"),
    ScanState.COMPLETED: ("Completed", "completed"),
    ScanState.COMPLETED_WITH_GAPS: ("Completed, unreadable ranges", "paused"),
    ScanState.CANCELLED: ("Stopped", "paused"),
    ScanState.FAILED: ("Failed", "failed"),
}
_VISUAL_STATES: Final = ("waiting", "searching", "paused", "completed", "failed")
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
        Binding("x", "stop", "Stop"),
        Binding("l", "release_lot", "Release results"),
        Binding("u", "skip_unreadable", "Skip unreadable"),
        Binding("right_square_bracket", "next_page", "Next page", key_display="]"),
        Binding("left_square_bracket", "previous_page", "Previous page", key_display="["),
        Binding("b", "back", "New search"),
    ]
    HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (90, "-wide")]  # noqa: RUF012
    VERTICAL_BREAKPOINTS = [(0, "-short"), (30, "-tall")]  # noqa: RUF012

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._pending_query: str | None = None
        self._pending_skip = False
        self._encoding = Encoding.UTF8
        self._query_text = ""
        self._source_text = ""
        self._run: RunSnapshot | None = None
        self._page = 0
        self._epoch = 0
        self._started_at: float | None = None
        self._finished_at: float | None = None
        self._last_admitted = 0
        self._displayed_count = 0
        self._terminal_notified = False
        self._throughput: deque[float] = deque(
            [0.0] * _THROUGHPUT_WINDOW, maxlen=_THROUGHPUT_WINDOW
        )

    @property
    def _app(self) -> Host:
        return host(self)

    def compose(self) -> ComposeResult:
        self._result_list = SearchResultList()
        self._status_label = Label("Opening...", id="search-status", classes="badge", markup=False)
        self._status_pulse = SearchStatusPulse(id="search-pulse")
        self._count_label = Digits("0", id="result-count")
        self._progress_bar = ProgressBar(
            total=None,
            show_eta=False,
            show_percentage=False,
            gradient=brand_gradient(),
            id="search-progress-bar",
        )
        self._progress_label = Label("0%", id="progress")
        self._sparkline = Sparkline([0.0], summary_function=max, id="search-throughput")
        self._rate_label = Label("0/s", id="search-rate")
        self._elapsed_label = Label("00:00", id="search-elapsed", classes="search-value")
        self._query_label = Label("-", id="search-query", classes="search-value", markup=False)
        self._source_label = Label(
            "-", id="search-partition", classes="search-value", markup=False
        )
        self._empty_hint = Label(
            "Opening the source…", id="search-empty-hint", classes="hint", markup=False
        )
        self._open_button = Button("Open", id="open-button", disabled=True, variant="primary")
        self._pause_button = Button("Pause", id="pause-button", disabled=True)
        self._stop_button = Button("Stop", id="stop-button", disabled=True, variant="warning")
        self._release_button = Button(
            "Release & continue", id="release-button", variant="warning"
        )
        self._release_button.display = False
        self._skip_button = Button(
            "Skip unreadable & retry", id="skip-button", variant="warning"
        )
        self._skip_button.display = False
        self._unreadable_label = Label("", id="search-unreadable-value", markup=False)
        self._unreadable_row = Horizontal(
            Label("Unreadable", classes="search-key"),
            self._unreadable_label,
            classes="search-meta-row",
            id="search-unreadable-row",
        )
        self._unreadable_row.display = False

        results_card = Vertical(
            self._empty_hint, self._result_list, id="search-results-card", classes="card"
        )
        results_card.border_title = "Results"
        results_card.border_subtitle = "0 found"
        self._results_card = results_card

        stats_panel = Vertical(
            Horizontal(self._status_pulse, self._status_label, id="search-status-row"),
            self._count_label,
            Label("results found", id="search-count-caption", classes="muted"),
            Horizontal(self._progress_bar, self._progress_label, id="search-progress-row"),
            Horizontal(
                Label("Throughput", classes="search-key"),
                self._rate_label,
                id="search-throughput-row",
            ),
            self._sparkline,
            Horizontal(
                Label("Query", classes="search-key"),
                self._query_label,
                classes="search-meta-row",
                id="search-meta-first",
            ),
            Horizontal(
                Label("Source", classes="search-key"),
                self._source_label,
                classes="search-meta-row",
            ),
            Horizontal(
                Label("Elapsed", classes="search-key"),
                self._elapsed_label,
                classes="search-meta-row",
            ),
            self._unreadable_row,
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
            self._stop_button,
            self._release_button,
            self._skip_button,
            Button("New search", id="back-button", variant="error"),
            id="search-actions",
            classes="action-bar",
        )
        yield Footer()

    def on_mount(self) -> None:
        motion.stagger_in((self._results_card, self._stats_panel), step=0.12, duration=motion.BASE)

    def on_screen_suspend(self) -> None:
        self._status_pulse.pause()

    def on_screen_resume(self) -> None:
        self._status_pulse.resume()

    # ------------------------------------------------------------------- start
    def begin(
        self,
        text: str,
        source_label: str,
        *,
        encoding: Encoding = Encoding.UTF8,
        skip_unreadable: bool = False,
    ) -> None:
        """Prepare for a new search; it starts once the source is open."""
        self._pending_query = text
        self._pending_skip = skip_unreadable
        self._encoding = encoding
        self._query_text = text
        self._source_text = source_label
        self._run = None
        self._page = 0
        self._epoch = 0
        self._started_at = None
        self._finished_at = None
        self._last_admitted = 0
        self._displayed_count = 0
        self._terminal_notified = False
        self._throughput.extend([0.0] * _THROUGHPUT_WINDOW)
        lines = [line for line in text.strip().splitlines() if line]
        self._result_list.form = TextForm(encoding.codec, encoding.unit)
        hex_query = encoding is Encoding.HEX
        self._result_list.highlight = printable_label(lines[0]) if lines and not hex_query else ""
        shown = printable_label(" ⏎ ".join(lines))
        if encoding is not Encoding.UTF8:
            shown = f"{shown}  ({encoding.value})"
        self._query_label.update(shown)
        self._source_label.update(printable_label(source_label))
        self._empty_hint.update("Opening the source…")
        self._unreadable_row.display = False
        self._skip_button.display = False
        self._set_status("Opening...", "waiting")

    # ---------------------------------------------------------------- snapshot
    async def apply_snapshot(self, snapshot: ControllerSnapshot) -> None:
        controller = self._app.controller
        if snapshot.phase is SourcePhase.FAILED:
            error = snapshot.open_error
            self.notify(
                error.user_message if error else "The source could not be opened.",
                title="Cannot open the source",
                severity="error",
            )
            self._pending_query = None
            controller.close_source()
            self.dismiss()
            return
        if snapshot.phase is SourcePhase.OPEN and self._pending_query is not None:
            text, self._pending_query = self._pending_query, None
            if controller.start_search(
                text, encoding=self._encoding, skip_unreadable=self._pending_skip
            ):
                self._started_at = monotonic()
                self._set_status("Searching...", "searching")
                self.set_focus(self._result_list)
                # This snapshot predates the new run: show it from the next one.
                return
            else:
                self.notify("The search could not start.", severity="error")
        if snapshot.health is not None and snapshot.health.name != "VALID":
            self._results_card.add_class("-error")
        run = snapshot.run
        if run is None or self._started_at is None:
            return
        self._run = run
        await self._refresh_results(run)
        self._refresh_state(run)

    async def _refresh_results(self, run: RunSnapshot) -> None:
        if run.retention_epoch != self._epoch:
            self._epoch = run.retention_epoch
            self._page = 0
        retained = run.counters.retained
        pages = max(1, ceil(retained / MAX_PAGE_SIZE))
        self._page = min(self._page, pages - 1)
        page = self._app.controller.page(self._page)
        if page is not None:
            await self._result_list.show_page((run.run_id, page.retention_epoch, self._page), page.rows)
        subtitle = f"{run.counters.admitted:,} found"
        if run.counters.discarded:
            subtitle += f" · {run.counters.discarded:,} released"
        if pages > 1:
            subtitle += f" · page {self._page + 1}/{pages}"
        self._results_card.border_subtitle = subtitle
        self._empty_hint.display = retained == 0
        if run.state is ScanState.FAILED and retained == 0:
            self._empty_hint.update("The scan stopped before finding any match.")
        elif run.state is ScanState.CANCELLED and run.counters.admitted == 0:
            self._empty_hint.update("Stopped: no match in the part searched so far.")
        elif run.state.terminal and run.counters.admitted == 0:
            self._empty_hint.update(
                "No matches found in this source. This does not prove the text is gone: "
                "encryption, compression or fragmentation can hide it."
            )
        elif retained == 0:
            self._empty_hint.update("Scanning… matches will appear here.")

    def _refresh_state(self, run: RunSnapshot) -> None:
        label, visual = _STATUS[run.state]
        self._set_status(label, visual)
        terminal = run.state.terminal
        self._pause_button.disabled = terminal or run.state is ScanState.CANCELLING
        self._pause_button.label = (
            "Resume" if run.state in (ScanState.PAUSED, ScanState.PAUSING) else "Pause"
        )
        self._stop_button.disabled = terminal or run.state is ScanState.CANCELLING
        self._release_button.display = run.state is ScanState.PAUSED_LIMIT
        self._skip_button.display = self._can_skip()
        if run.unreadable is not None:
            self._unreadable_row.display = True
            gaps = len(run.unreadable.gaps)
            self._unreadable_label.update(
                f"{gaps:,} range{'s' if gaps != 1 else ''} · "
                f"{run.unreadable.unreadable_bytes:,} bytes skipped"
            )
        self._open_button.disabled = self._result_list.selected_hit() is None
        self._progress_bar.update(total=100, progress=run.progress)
        self._progress_label.update(f"{run.progress}%")
        self._tick_counter(run.counters.admitted, final=terminal)
        if run.state is ScanState.RUNNING:
            self._throughput.append(float(run.counters.admitted - self._last_admitted))
            self._sparkline.data = list(self._throughput)
        # A flat series renders as a full block: show the graph once it moves.
        self._sparkline.visible = max(self._throughput) > 0
        self._last_admitted = run.counters.admitted
        last_second = list(self._throughput)[-_TICKS_PER_SECOND:]
        rate = sum(last_second) * _TICKS_PER_SECOND / max(1, len(last_second))
        self._rate_label.update(f"{rate:,.0f}/s")
        if self._started_at is not None:
            if terminal and self._finished_at is None:
                self._finished_at = monotonic()
            end = self._finished_at or monotonic()
            self._elapsed_label.update(_format_elapsed(end - self._started_at))
        if terminal and not self._terminal_notified:
            self._terminal_notified = True
            self._notify_terminal(run)
        self._sync_bindings()

    def _notify_terminal(self, run: RunSnapshot) -> None:
        count = run.counters.admitted
        noun = "result" if count == 1 else "results"
        if run.state is ScanState.COMPLETED:
            self._flash_status_badge("success")
            self.notify(f"Search completed — {count:,} {noun}", title="Scan finished")
        elif run.state is ScanState.COMPLETED_WITH_GAPS:
            unreadable = run.unreadable
            skipped = unreadable.unreadable_bytes if unreadable is not None else 0
            self.notify(
                f"Search completed — {count:,} {noun}. {skipped:,} unreadable bytes were "
                "skipped: nothing can be found inside them.",
                title="Scan finished with unreadable ranges",
                severity="warning",
            )
        elif run.state is ScanState.CANCELLED:
            self.notify(f"Search stopped — {count:,} {noun} kept", title="Scan stopped")
        else:
            self._flash_status_badge("error")
            message = run.error.user_message if run.error else "The scan failed."
            if self._can_skip():
                message += " Press u to search again, skipping unreadable ranges."
            self.notify(message, title="Scan failed", severity="error")

    def _tick_counter(self, target: int, *, final: bool) -> None:
        shown = self._displayed_count
        if final or target <= shown or not motion.enabled(self):
            shown = target
        else:
            shown += max(1, ceil((target - shown) * _COUNTER_EASING))
        self._displayed_count = shown
        self._count_label.update(str(shown))

    def _flash_status_badge(self, variable: str) -> None:
        color = self.app.theme_variables.get(variable)
        if color:
            motion.flash(self._status_label, Color.parse(color).with_alpha(0.75), duration=0.6)

    def _set_status(self, label: str, visual: str) -> None:
        self._status_label.update(label)
        if not self.is_mounted:
            return
        for variant in _BADGE_VARIANTS.values():
            self._status_label.remove_class(variant)
        if visual in _BADGE_VARIANTS:
            self._status_label.add_class(_BADGE_VARIANTS[visual])
        for name in _VISUAL_STATES:
            self._stats_panel.set_class(name == visual, f"-{name}")
        self._status_pulse.set_state(visual)

    @property
    def status_text(self) -> str:
        return str(self._status_label.render())

    # ----------------------------------------------------------------- actions
    async def on_button_pressed(self, event: Button.Pressed) -> None:
        actions = {
            "open-button": self.action_open_result,
            "pause-button": self.action_toggle_pause,
            "stop-button": self.action_stop,
            "release-button": self.action_release_lot,
            "skip-button": self.action_skip_unreadable,
            "back-button": self.action_back,
        }
        action = actions.get(event.button.id or "")
        if action is not None:
            event.stop()
            await action()

    def on_list_view_highlighted(self) -> None:
        self._open_button.disabled = self._result_list.selected_hit() is None
        self._sync_bindings()

    def _sync_bindings(self) -> None:
        run = self._run
        sync_bindings(
            self,
            self._result_list.selected_hit() is not None,
            run.state if run is not None else None,
            run is not None and run.counters.retained > MAX_PAGE_SIZE,
        )

    async def action_open_result(self) -> None:
        hit = self._result_list.selected_hit()
        if hit is not None:
            log.info("search - Opening a result")
            await self._app.open_result(hit)

    async def action_toggle_pause(self) -> None:
        run = self._run
        if run is None or run.state.terminal:
            return
        if run.state in (ScanState.PAUSED, ScanState.PAUSING):
            self._app.controller.resume()
        else:
            self._app.controller.pause()

    async def action_stop(self) -> None:
        self._app.controller.stop()

    async def action_release_lot(self) -> None:
        run = self._run
        if run is None or run.state is not ScanState.PAUSED_LIMIT:
            return
        epoch = run.retention_epoch

        def answered(confirmed: bool | None) -> None:
            if confirmed and not self._app.controller.release_results(epoch):
                self.notify("The results changed; nothing was released.", severity="warning")

        self.app.push_screen(
            ConfirmModal(
                "Release these results?",
                f"The {run.counters.retained:,} results shown will no longer be browsable "
                "(blocks already added to the selection are kept). The scan then continues.",
                "Release & continue",
            ),
            answered,
        )

    def _can_skip(self) -> bool:
        return self._pending_query is None and self._app.controller.can_skip_unreadable()

    async def action_skip_unreadable(self) -> None:
        if not self._can_skip():
            return

        def answered(confirmed: bool | None) -> None:
            if confirmed and self._can_skip():
                log.info("search - Searching again, skipping unreadable ranges")
                self.begin(
                    self._query_text,
                    self._source_text,
                    encoding=self._encoding,
                    skip_unreadable=True,
                )

        self.app.push_screen(
            ConfirmModal(
                "Skip unreadable ranges?",
                "The source reported a read error. RecoverPy can search it again and "
                "skip the ranges it cannot read: no match can be found inside them. "
                "A failing disk may get worse with every read: if the data matters, "
                "first make an image of the disk with a dedicated tool (such as GNU "
                "ddrescue), then search the image.",
                "Search again",
            ),
            answered,
        )

    async def action_next_page(self) -> None:
        run = self._run
        if run is not None and (self._page + 1) * MAX_PAGE_SIZE < run.counters.retained:
            self._page += 1
            await self._refresh_results(run)

    async def action_previous_page(self) -> None:
        if self._run is not None and self._page > 0:
            self._page -= 1
            await self._refresh_results(self._run)

    async def action_back(self) -> None:
        log.info("search - Back to a new search")
        self._pending_query = None
        self._app.controller.close_source()
        self.dismiss()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        run = self._run
        # None greys an action out; False hides what does not apply now.
        if action == "open_result":
            return True if self._result_list.selected_hit() is not None else None
        if action in ("toggle_pause", "stop"):
            return run is not None and not run.state.terminal
        if action == "skip_unreadable":
            return self._can_skip()
        if action == "release_lot":
            return run is not None and run.state is ScanState.PAUSED_LIMIT
        if action in ("next_page", "previous_page"):
            return run is not None and run.counters.retained > MAX_PAGE_SIZE
        return True
