"""Search screen: state of the scan and paged results (driven by snapshots)."""

from __future__ import annotations

from math import ceil
from typing import Any, ClassVar, Final

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.widgets import ListView

from recoverpy.lib.application.models import ControllerSnapshot, SourcePhase
from recoverpy.lib.search.models import (
    MAX_PAGE_SIZE,
    RunSnapshot,
    ScanState,
    SearchTerms,
    ViewPage,
)
from recoverpy.lib.text.text_processing import TextForm
from recoverpy.log.logger import log
from recoverpy.ui.host import sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.screens.page import PageScreen
from recoverpy.ui.widgets.actions import Action
from recoverpy.ui.widgets.live_label import LiveLabel
from recoverpy.ui.widgets.result_filter import ResultFilter
from recoverpy.ui.widgets.rounded import Card
from recoverpy.ui.widgets.scan_card import ScanCard
from recoverpy.ui.widgets.search_result_list import SearchResultList

_WHOLE_SOURCE: Final = (ScanState.COMPLETED, ScanState.COMPLETED_WITH_GAPS)
_MAP_PAGES_PER_TICK: Final = 5
_PAUSED: Final = (ScanState.PAUSED, ScanState.PAUSING)


class SearchScreen(PageScreen[None]):
    LAYOUT = "-workspace"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "open_result", "Open", show=False),
        Binding("p", "pause", "Pause"),
        Binding("p", "resume", "Resume"),
        Binding("x", "stop", "Stop"),
        Binding("f", "filter", "Filter"),
        Binding("g", "group", "Group copies"),
        Binding("g", "ungroup", "Ungroup copies"),
        Binding("l", "release_lot", "Clear and continue"),
        Binding("u", "skip_unreadable", "Skip unreadable parts"),
        Binding("left_square_bracket", "previous_page", "Previous page", key_display="["),
        Binding("right_square_bracket", "next_page", "Next page", key_display="]"),
        Binding("b,escape", "back", "New search", key_display="b"),
    ]
    ACTIONS = (
        Action("back", "New search", "b", back=True),
        Action("pause", "Pause", "p"),
        Action("resume", "Resume", "p"),
        Action("stop", "Stop", "x"),
        Action("release_lot", "Clear and continue", "l"),
        Action("skip_unreadable", "Skip unreadable parts", "u"),
        Action("open_result", "Open", "⏎", "primary"),
    )

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._terms = SearchTerms("")
        self._pending = False  # the search waits for the source
        self._skip_unreadable = False
        self._run: RunSnapshot | None = None
        self._view: ViewPage | None = None
        self._grouped = False
        self._page = 0
        self._epoch = 0
        self._started = False
        self._mapped = 0

    def compose_body(self) -> ComposeResult:
        self._scan_card = ScanCard()
        self._results_card = Card(title="Results", id="results-card")
        self._no_match = LiveLabel("No match", id="no-match", classes="empty")
        self._no_match.display = False
        self._filter = ResultFilter(id="results-filter")
        self._result_list = SearchResultList()
        with Horizontal(id="search-columns"):
            with self._results_card:
                yield self._filter
                yield self._no_match
                yield self._result_list
            yield self._scan_card

    def on_screen_suspend(self) -> None:
        self._scan_card.pause_animation()

    def on_screen_resume(self) -> None:
        self._scan_card.resume_animation()

    # ------------------------------------------------------------------- start
    def begin(self, terms: SearchTerms, *, skip_unreadable: bool = False) -> None:
        """Prepare for a new search; it starts once the source is open."""
        self._terms = terms
        self._pending = True
        self._skip_unreadable = skip_unreadable
        self._run = None
        self._view = None
        self._grouped = False
        self._filter.close()
        self._page = 0
        self._epoch = 0
        self._started = False
        self._mapped = 0
        self._scan_card.reset()
        self._result_list.form = TextForm(terms.encoding.codec, terms.encoding.unit)
        self._result_list.highlight = self._app.searched
        self._no_match.display = False

    # ---------------------------------------------------------------- snapshot
    async def apply_snapshot(self, snapshot: ControllerSnapshot) -> None:
        controller = self._app.controller
        if snapshot.phase is SourcePhase.FAILED:
            error = snapshot.open_error
            self.notify(
                error.user_message if error else "The source could not be opened.",
                severity="error",
            )
            self._pending = False
            controller.close_source()
            self.dismiss()
            return
        if snapshot.phase is SourcePhase.OPEN and self._pending:
            if not self.settled:
                return  # the search would slow the entrance of the screen down
            self._pending = False
            if controller.start_search(
                self._terms.text,
                encoding=self._terms.encoding,
                ignore_case=self._terms.ignore_case,
                skip_unreadable=self._skip_unreadable,
            ):
                self._started = True
                self._scan_card.start()
                self.set_focus(self._result_list)
                # This snapshot predates the new run: show it from the next one.
                return
            self.notify("The search could not start.", severity="error")
        run = snapshot.run
        if run is None or not self._started:
            return
        self._run = run
        await self._refresh_results(run)
        self._refresh_state(run)
        if snapshot.health is not None and snapshot.health.name != "VALID":
            self._scan_card.show_notice("The source changed or was removed.", error=True)

    async def _refresh_results(self, run: RunSnapshot) -> None:
        if run.retention_epoch != self._epoch:
            self._epoch = run.retention_epoch
            self._page = 0
            self._mapped = 0
        view = self._app.controller.results(self._page)
        if view is None:
            return
        self._view = view
        await self._result_list.show_page((run.run_id, view.version, view.number), view.rows)
        self._results_card.note = self._describe_view(run, view)
        nothing_found = run.state in _WHOLE_SOURCE and run.counters.admitted == 0
        all_filtered_out = 0 < run.counters.retained == view.examined and view.total == 0
        self._no_match.display = nothing_found or all_filtered_out

    def _describe_view(self, run: RunSnapshot, view: ViewPage) -> str:
        parts = []
        if run.counters.discarded:
            parts.append(f"{run.counters.discarded:,} cleared")
        if self._filter.value.strip() or self._grouped:
            parts.append(f"{view.total:,} of {run.counters.retained:,}")
        if self._pages() > 1:
            parts.append(f"page {view.number + 1}/{self._pages()}")
        return "   ".join(parts)

    def _pages(self) -> int:
        return max(1, ceil(self._view.total / MAX_PAGE_SIZE)) if self._view is not None else 1

    def _refresh_state(self, run: RunSnapshot) -> None:
        self._scan_card.show(run, self._new_offsets())
        self._sync_bindings()

    def _new_offsets(self) -> list[int]:
        """Where the new results are; the many of a large page come over a few ticks."""
        found: list[int] = []
        for _ in range(_MAP_PAGES_PER_TICK):
            number, start = divmod(self._mapped, MAX_PAGE_SIZE)
            page = self._app.controller.page(number)
            rows = page.rows[start:] if page is not None else ()
            found += [hit.offset for hit in rows]
            self._mapped += len(rows)
            if start + len(rows) < MAX_PAGE_SIZE:
                break
        return found

    @property
    def status_text(self) -> str:
        return self._scan_card.status

    # ----------------------------------------------------------------- actions
    def on_list_view_highlighted(self) -> None:
        self._sync_bindings()

    def _sync_bindings(self) -> None:
        run = self._run
        sync_bindings(
            self,
            self._result_list.selected_hit() is not None,
            run.state if run is not None else None,
            run is not None and run.counters.retained > 0,
            self._pages(),
            self._page,
            self._grouped,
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
        return not self._pending and self._app.controller.can_skip_unreadable()

    def action_skip_unreadable(self) -> None:
        def answered(confirmed: bool | None) -> None:
            if confirmed and self._can_skip():
                log.info("search - Searching again, skipping unreadable ranges")
                self.begin(self._terms, skip_unreadable=True)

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
        if self._run is not None and 0 <= page < self._pages():
            self._page = page
            await self._refresh_results(self._run)

    async def _change_view(self) -> None:
        self._app.controller.show_results(self._filter.value, grouped=self._grouped)
        self._page = 0
        if self._run is not None:
            await self._refresh_results(self._run)
        self._sync_bindings()

    def action_filter(self) -> None:
        self._filter.open()

    @on(ResultFilter.Changed)
    async def _filter_changed(self) -> None:
        await self._change_view()

    @on(ResultFilter.Left)
    def _filter_left(self) -> None:
        self.set_focus(self._result_list)

    async def action_group(self) -> None:
        self._grouped = True
        await self._change_view()

    async def action_ungroup(self) -> None:
        self._grouped = False
        await self._change_view()

    async def action_next_page(self) -> None:
        await self._show_page(self._page + 1)

    async def action_previous_page(self) -> None:
        await self._show_page(self._page - 1)

    def action_back(self) -> None:
        log.info("search - Back to a new search")
        self._pending = False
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
            return self._page + 1 < self._pages()
        if action in ("filter", "group", "ungroup"):
            if run is None or not run.counters.retained:
                return False
            return action == "filter" or self._grouped is (action == "ungroup")
        return True
