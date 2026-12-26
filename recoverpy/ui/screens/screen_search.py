"""Search screen: state of the scan and paged results (driven by snapshots)."""

from __future__ import annotations

from math import ceil
from time import monotonic
from typing import ClassVar, Final

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Footer, Label, ListView, ProgressBar

from recoverpy.lib.application.models import ControllerSnapshot, SourcePhase
from recoverpy.lib.search.models import MAX_PAGE_SIZE, Encoding, RunSnapshot, ScanState
from recoverpy.lib.text.text_processing import TextForm
from recoverpy.log.logger import log
from recoverpy.ui.host import Host, host, sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.theme import brand_gradient
from recoverpy.ui.widgets.search_result_list import SearchResultList
from recoverpy.ui.widgets.search_status_pulse import SearchStatusPulse
from recoverpy.ui.widgets.top_bar import TopBar

# Scan state -> (label, visual state).
_STATUS: Final[dict[ScanState, tuple[str, str]]] = {
    ScanState.RUNNING: ("Searching", "searching"),
    ScanState.PAUSING: ("Pausing", "paused"),
    ScanState.PAUSED: ("Paused", "paused"),
    ScanState.PAUSED_LIMIT: ("Paused", "paused"),
    ScanState.CANCELLING: ("Stopping", "paused"),
    ScanState.COMPLETED: ("Completed", "completed"),
    ScanState.COMPLETED_WITH_GAPS: ("Completed, except unreadable parts", "paused"),
    ScanState.CANCELLED: ("Stopped", "paused"),
    ScanState.FAILED: ("Failed", "failed"),
}
_WHOLE_SOURCE: Final = (ScanState.COMPLETED, ScanState.COMPLETED_WITH_GAPS)
_PAUSED: Final = (ScanState.PAUSED, ScanState.PAUSING)


def _format_elapsed(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


class SearchScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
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

    @property
    def _app(self) -> Host:
        return host(self)

    def compose(self) -> ComposeResult:
        self._status_pulse = SearchStatusPulse(id="search-pulse")
        self._status_label = Label("Opening", id="search-status", markup=False)
        self._summary_label = Label("", id="search-summary", markup=False)
        self._progress_bar = ProgressBar(
            total=100,
            show_eta=False,
            show_percentage=False,
            gradient=brand_gradient(),
            id="search-progress-bar",
        )
        # What the user must know about the scan; it stays on the screen.
        self._notice = Label("", id="search-notice", markup=False)
        self._notice.display = False
        self._no_match = Label("No match", id="no-match")
        self._no_match.display = False
        self._result_list = SearchResultList()

        yield TopBar()
        with Vertical(classes="page"):
            with Horizontal(id="search-state"):
                yield self._status_pulse
                yield self._status_label
                yield self._summary_label
            yield self._progress_bar
            yield self._notice
            yield self._no_match
            yield self._result_list
        yield Footer(show_command_palette=False)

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
        self._page = min(self._page, self._pages(run) - 1)
        page = self._app.controller.page(self._page)
        if page is not None:
            await self._result_list.show_page((run.run_id, page.retention_epoch, self._page), page.rows)
        self._no_match.display = run.state in _WHOLE_SOURCE and run.counters.admitted == 0

    @staticmethod
    def _pages(run: RunSnapshot) -> int:
        return max(1, ceil(run.counters.retained / MAX_PAGE_SIZE))

    def _refresh_state(self, run: RunSnapshot) -> None:
        label, visual = _STATUS[run.state]
        whole = run.state in _WHOLE_SOURCE
        self._status_label.update(label if whole else f"{label}  {run.progress}%")
        self._status_pulse.set_state(visual)
        self._progress_bar.update(progress=run.progress)
        self._summary_label.update(self._summary(run))
        self._explain(run)
        self._sync_bindings()

    def _summary(self, run: RunSnapshot) -> str:
        parts = [_plural(run.counters.admitted, "result")]
        if run.counters.discarded:
            parts.append(f"{run.counters.discarded:,} cleared")
        if self._pages(run) > 1:
            parts.append(f"page {self._page + 1}/{self._pages(run)}")
        if self._started_at is not None:
            if run.state.terminal and self._finished_at is None:
                self._finished_at = monotonic()
            parts.append(_format_elapsed((self._finished_at or monotonic()) - self._started_at))
        return "   ".join(parts)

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
    async def _open_result(self) -> None:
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
        # Only the actions that apply now are shown.
        run = self._run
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
