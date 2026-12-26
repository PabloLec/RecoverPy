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
from recoverpy.lib.search.models import MAX_PAGE_SIZE, Encoding, RunSnapshot, ScanState
from recoverpy.lib.text.text_processing import TextForm
from recoverpy.log.logger import log
from recoverpy.ui.host import sync_bindings
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.screens.page import PageScreen
from recoverpy.ui.widgets.actions import Action
from recoverpy.ui.widgets.live_label import LiveLabel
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
        self._pending_query: str | None = None
        self._pending_skip = False
        self._encoding = Encoding.UTF8
        self._query_text = ""
        self._run: RunSnapshot | None = None
        self._page = 0
        self._epoch = 0
        self._started = False
        self._mapped = 0

    def compose_body(self) -> ComposeResult:
        self._scan_card = ScanCard()
        self._results_card = Card(title="Results", id="results-card")
        self._no_match = LiveLabel("No match", id="no-match", classes="empty")
        self._no_match.display = False
        self._result_list = SearchResultList()
        with Horizontal(id="search-columns"):
            with self._results_card:
                yield self._no_match
                yield self._result_list
            yield self._scan_card

    def on_screen_suspend(self) -> None:
        self._scan_card.pause_animation()

    def on_screen_resume(self) -> None:
        self._scan_card.resume_animation()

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
        self._started = False
        self._mapped = 0
        self._scan_card.reset()
        self._result_list.form = TextForm(encoding.codec, encoding.unit)
        self._result_list.highlight = self._app.searched_line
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
            self._pending_query = None
            controller.close_source()
            self.dismiss()
            return
        if snapshot.phase is SourcePhase.OPEN and self._pending_query is not None:
            if not self.settled:
                return  # the search would slow the entrance of the screen down
            text, self._pending_query = self._pending_query, None
            if controller.start_search(
                text, encoding=self._encoding, skip_unreadable=self._pending_skip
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
