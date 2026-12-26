"""Search screen: state of the scan and paged results (driven by snapshots)."""

from __future__ import annotations

from math import ceil
from time import monotonic
from typing import ClassVar, Final

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.screen import Screen
from textual.widgets import Label, ListView, ProgressBar

from recoverpy.lib.application.models import ControllerSnapshot, SourcePhase
from recoverpy.lib.search.models import MAX_PAGE_SIZE, Encoding, RunSnapshot, ScanState
from recoverpy.lib.text.text_processing import TextForm
from recoverpy.log.logger import log
from recoverpy.ui import motion
from recoverpy.ui.host import Host, host, sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.widgets.actions import Action, ActionBar, Keys
from recoverpy.ui.widgets.disk_map import DiskMap
from recoverpy.ui.widgets.dots import DotCount
from recoverpy.ui.widgets.live_label import LiveLabel
from recoverpy.ui.widgets.rounded import Card
from recoverpy.ui.widgets.search_result_list import SearchResultList
from recoverpy.ui.widgets.search_status_pulse import SearchStatusPulse
from recoverpy.ui.widgets.source_list import format_size
from recoverpy.ui.widgets.top_bar import TopBar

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
_WHOLE_SOURCE: Final = (ScanState.COMPLETED, ScanState.COMPLETED_WITH_GAPS)
_MAP_PAGES_PER_TICK: Final = 5
_PAUSED: Final = (ScanState.PAUSED, ScanState.PAUSING)


def _format_elapsed(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


class SearchScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "open_result", "Open", show=False),
        Binding("p", "pause", "Pause"),
        Binding("p", "resume", "Resume"),
        Binding("x", "stop", "Stop"),
        Binding("l", "release_lot", "Clear and continue"),
        Binding("u", "skip_unreadable", "Skip unreadable parts"),
        Binding("left_square_bracket", "previous_page", "Previous page", key_display="["),
        Binding("right_square_bracket", "next_page", "Next page", key_display="]"),
        Binding("b,escape", "back", "New search", key_display="b"),
    ]

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._pending_query: str | None = None
        self._pending_skip = False
        self._encoding = Encoding.UTF8
        self._query_text = ""
        self._run: RunSnapshot | None = None
        self._page = 0
        self._epoch = 0
        self._started_at: float | None = None
        self._finished_at: float | None = None
        self._mapped = 0
        self._progress = 0

    @property
    def _app(self) -> Host:
        return host(self)

    def compose(self) -> ComposeResult:
        self._status_pulse = SearchStatusPulse(id="search-pulse")
        self._status_label = LiveLabel("Opening", id="search-status", markup=False)
        self._progress_label = LiveLabel("0%", id="search-progress")
        self._progress_bar = ProgressBar(
            total=100, show_eta=False, show_percentage=False, id="search-progress-bar"
        )
        self._count = DotCount(id="search-count")
        self._count_noun = LiveLabel("results", id="search-count-noun")
        self._map = DiskMap(id="disk-map")
        self._read_label = LiveLabel("", classes="fact")
        self._speed_label = LiveLabel("", classes="fact")
        self._elapsed_label = LiveLabel("", classes="fact")
        self._left_label = LiveLabel("", classes="fact")
        # What the user must know about the scan; it stays on the screen.
        self._notice = LiveLabel("", id="search-notice", markup=False)
        self._notice.display = False
        self._no_match = LiveLabel("No match", id="no-match")
        self._no_match.display = False
        self._result_list = SearchResultList()

        self._results_card = Card(title="Results", id="results-card")

        yield TopBar()
        with Horizontal(classes="page"):
            with self._results_card:
                yield self._no_match
                yield self._result_list
            with Card(title="Scan", id="scan-card"):
                with Horizontal(id="search-state"):
                    yield self._status_pulse
                    yield self._status_label
                    yield self._progress_label
                yield self._progress_bar
                yield self._notice
                with Horizontal(id="search-count-row"):
                    yield self._count
                    yield self._count_noun
                yield self._map
                for name, value in (
                    ("Read", self._read_label),
                    ("Speed", self._speed_label),
                    ("Elapsed", self._elapsed_label),
                    ("Left", self._left_label),
                ):
                    with Horizontal(classes="fact-row"):
                        yield Label(name, classes="fact-name")
                        yield value
        yield ActionBar(
            Action("open_result", "Open", "⏎", "primary"),
            Action("pause", "Pause", "p"),
            Action("resume", "Resume", "p"),
            Action("stop", "Stop", "x"),
            Action("release_lot", "Clear and continue", "l"),
            Action("skip_unreadable", "Skip unreadable parts", "u"),
            Action("back", "New search", "b"),
        )
        yield Keys()

    def on_mount(self) -> None:
        motion.rise_in(self.query(".card"))

    def on_screen_suspend(self) -> None:
        self._status_pulse.pause()

    def on_screen_resume(self) -> None:
        self._status_pulse.resume()

    # ------------------------------------------------------------------- start
    def begin(
        self, text: str, *, encoding: Encoding = Encoding.UTF8, skip_unreadable: bool = False
    ) -> None:
        """Prepare for a new search; it starts once the source is open."""
        self._pending_query = text
        self._pending_skip = skip_unreadable
        self._encoding = encoding
        self._query_text = text
        self._run = None
        self._page = 0
        self._epoch = 0
        self._started_at = None
        self._finished_at = None
        self._mapped = 0
        self._map.clear()
        self._result_list.form = TextForm(encoding.codec, encoding.unit)
        self._result_list.highlight = self._app.searched_line
        self._show_notice("")
        self._no_match.display = False
        self._status_label.update("Opening")
        self._status_pulse.set_state("waiting")

    # ---------------------------------------------------------------- snapshot
    async def apply_snapshot(self, snapshot: ControllerSnapshot) -> None:
        controller = self._app.controller
        if snapshot.phase is SourcePhase.FAILED:
            error = snapshot.open_error
            self.notify(
                error.user_message if error else "The source could not be opened.",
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
                self.set_focus(self._result_list)
                # This snapshot predates the new run: show it from the next one.
                return
            self.notify("The search could not start.", severity="error")
        run = snapshot.run
        if run is None or self._started_at is None:
            return
        self._run = run
        await self._refresh_results(run)
        self._refresh_state(run)
        if snapshot.health is not None and snapshot.health.name != "VALID":
            self._show_notice("The source changed or was removed.", "-error")

    async def _refresh_results(self, run: RunSnapshot) -> None:
        if run.retention_epoch != self._epoch:
            self._epoch = run.retention_epoch
            self._page = 0
            self._mapped = 0
        self._page = min(self._page, self._pages(run) - 1)
        page = self._app.controller.page(self._page)
        if page is not None:
            await self._result_list.show_page((run.run_id, page.retention_epoch, self._page), page.rows)
        title = f"page {self._page + 1}/{self._pages(run)}" if self._pages(run) > 1 else ""
        if run.counters.discarded:
            title = f"{run.counters.discarded:,} cleared  {title}".rstrip()
        self._results_card.note = title
        self._no_match.display = run.state in _WHOLE_SOURCE and run.counters.admitted == 0

    @staticmethod
    def _pages(run: RunSnapshot) -> int:
        return max(1, ceil(run.counters.retained / MAX_PAGE_SIZE))

    def _refresh_state(self, run: RunSnapshot) -> None:
        label, visual = _STATUS[run.state]
        self._status_label.update(label)
        self._status_pulse.set_state(visual)
        self._progress_label.update(f"{run.progress}%")
        self._show_progress(run.progress)
        self._count.show(run.counters.admitted)
        self._count_noun.update("result" if run.counters.admitted == 1 else "results")
        self._refresh_map(run)
        self._refresh_facts(run)
        self._explain(run)
        self._sync_bindings()

    def _show_progress(self, progress: int) -> None:
        if progress == self._progress:
            return  # animating to the same value again would never end
        forward, self._progress = progress > self._progress, progress
        if forward:
            self._progress_bar.animate(
                "progress", float(progress), duration=motion.BASE, easing=motion.EASE_OUT
            )
        else:
            self._progress_bar.update(progress=progress)

    def _refresh_map(self, run: RunSnapshot) -> None:
        """Place the new results; the many of a large page come over a few ticks."""
        found: list[int] = []
        for _ in range(_MAP_PAGES_PER_TICK):
            number, start = divmod(self._mapped, MAX_PAGE_SIZE)
            page = self._app.controller.page(number)
            rows = page.rows[start:] if page is not None else ()
            found += [hit.offset for hit in rows]
            self._mapped += len(rows)
            if start + len(rows) < MAX_PAGE_SIZE:
                break
        gaps = run.unreadable.gaps if run.unreadable is not None else ()
        self._map.show(
            read=run.frontier,
            size=run.size,
            found=found,
            unreadable=[(gap.start, gap.end) for gap in gaps],
            reading=run.state is ScanState.RUNNING,
        )

    def _refresh_facts(self, run: RunSnapshot) -> None:
        if self._started_at is None:
            return
        if run.state.terminal and self._finished_at is None:
            self._finished_at = monotonic()
        elapsed = (self._finished_at or monotonic()) - self._started_at
        speed = run.frontier / elapsed if elapsed > 0 else 0.0
        self._read_label.update(f"{format_size(run.frontier)} of {format_size(run.size)}")
        self._speed_label.update(f"{format_size(int(speed))}/s")
        self._elapsed_label.update(_format_elapsed(elapsed))
        left = (run.size - run.frontier) / speed if speed and not run.state.terminal else 0.0
        self._left_label.update("—" if run.state.terminal else _format_elapsed(left))

    def _explain(self, run: RunSnapshot) -> None:
        if run.state is ScanState.FAILED:
            self._show_notice(run.error.user_message if run.error else "The scan failed.", "-error")
        elif run.state is ScanState.PAUSED_LIMIT:
            self._show_notice("Too many results to keep more.")
        elif run.unreadable is not None and run.unreadable.gaps:
            self._show_notice(
                f"{run.unreadable.unreadable_bytes:,} bytes could not be read, "
                f"in {_plural(len(run.unreadable.gaps), 'place')}."
            )
        else:
            self._show_notice("")

    def _show_notice(self, text: str, kind: str = "") -> None:
        self._notice.update(text)
        self._notice.display = bool(text)
        self._notice.set_class(kind == "-error", "-error")

    @property
    def status_text(self) -> str:
        return str(self._status_label.render())

    # ----------------------------------------------------------------- actions
    def on_list_view_highlighted(self) -> None:
        self._sync_bindings()

    def _sync_bindings(self) -> None:
        run = self._run
        sync_bindings(
            self,
            self._result_list.selected_hit() is not None,
            run.state if run is not None else None,
            self._pages(run) if run is not None else 0,
            self._page,
        )

    @on(ListView.Selected)
    async def action_open_result(self) -> None:
        hit = self._result_list.selected_hit()
        if hit is not None:
            log.info("search - Opening a result")
            await self._app.open_result(hit)

    def action_pause(self) -> None:
        self._app.controller.pause()

    def action_resume(self) -> None:
        self._app.controller.resume()

    def action_stop(self) -> None:
        self._app.controller.stop()

    def action_release_lot(self) -> None:
        run = self._run
        if run is None or run.state is not ScanState.PAUSED_LIMIT:
            return
        epoch = run.retention_epoch

        def answered(confirmed: bool | None) -> None:
            if confirmed and not self._app.controller.release_results(epoch):
                self.notify("The results changed; nothing was cleared.", severity="warning")

        self.app.push_screen(
            ConfirmModal(
                "Clear these results?",
                f"The {run.counters.retained:,} results leave the list, then the search "
                "continues. Selected blocks are kept.",
                "Clear and continue",
            ),
            answered,
        )

    def _can_skip(self) -> bool:
        return self._pending_query is None and self._app.controller.can_skip_unreadable()

    def action_skip_unreadable(self) -> None:
        def answered(confirmed: bool | None) -> None:
            if confirmed and self._can_skip():
                log.info("search - Searching again, skipping unreadable ranges")
                self.begin(self._query_text, encoding=self._encoding, skip_unreadable=True)

        self.app.push_screen(
            ConfirmModal(
                "Search again without the unreadable parts?",
                "Reading a failing disk can damage it further. If the data matters, copy "
                "the disk to an image first (GNU ddrescue), then search the image.",
                "Search again",
            ),
            answered,
        )

    async def _show_page(self, page: int) -> None:
        if self._run is not None and 0 <= page < self._pages(self._run):
            self._page = page
            await self._refresh_results(self._run)

    async def action_next_page(self) -> None:
        await self._show_page(self._page + 1)

    async def action_previous_page(self) -> None:
        await self._show_page(self._page - 1)

    def action_back(self) -> None:
        log.info("search - Back to a new search")
        self._pending_query = None
        self._app.controller.close_source()
        self.dismiss()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # None greys an action out; False hides what does not apply now.
        run = self._run
        if action == "open_result":
            return True if self._result_list.selected_hit() is not None else None
        active = run is not None and not run.state.terminal
        paused = run is not None and run.state in _PAUSED
        if action == "pause":
            return active and not paused
        if action == "resume":
            return paused
        if action == "stop":
            return active
        if action == "skip_unreadable":
            return self._can_skip()
        if action == "release_lot":
            return run is not None and run.state is ScanState.PAUSED_LIMIT
        if action == "previous_page":
            return self._page > 0
        if action == "next_page":
            return run is not None and self._page + 1 < self._pages(run)
        return True
