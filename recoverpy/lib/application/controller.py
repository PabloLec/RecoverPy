"""Headless application controller (reference §16.4, §26.2, §30.3).

Ownership is per controller, not per screen. Every public method is
non-blocking and meant for the UI thread: native opens, reads, joins and the
source close all run on owned, non-daemon workers. The UI learns about
progress only through `poll()`, which returns an immutable snapshot.

Ownership chain for one source:
OpenHandoff (until claim) -> controller (session, run, preview worker) ->
one closer thread that waits for the run and the preview worker to really
return, then closes the transport exactly once.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import count
from threading import Event, Thread

from recoverpy.lib.application.consent import ExportAttempt
from recoverpy.lib.application.models import (
    ControllerSnapshot,
    Preview,
    SaveStart,
    SourcePhase,
    Surroundings,
)
from recoverpy.lib.application.priority import InterfacePriority
from recoverpy.lib.application.result_view import ResultView
from recoverpy.lib.application.surroundings import BlockReader, find_surroundings
from recoverpy.lib.application.workers import HandoffState, LatestWorker, OpenHandoff
from recoverpy.lib.export.contracts import no_guard
from recoverpy.lib.export.models import (
    AddResult,
    ExportFormat,
    SaveKind,
    SaveOutcome,
    SelectedBlock,
)
from recoverpy.lib.export.policy import ExportRefused
from recoverpy.lib.export.selection import Selection
from recoverpy.lib.export.service import ExportService
from recoverpy.lib.search.capture import Capture, compare_hit
from recoverpy.lib.search.engine import ScanCancelled, ScanRun
from recoverpy.lib.search.models import (
    Encoding,
    Hit,
    ResultPage,
    RetentionBudget,
    RunSnapshot,
    ScanSettings,
    ScanState,
    ViewPage,
)
from recoverpy.lib.search.query import QueryError, SearchQuery, parse_query
from recoverpy.lib.storage.contracts import TopologyProbe
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.models import (
    DiscoveryReport,
    HealthState,
    SourceDescriptor,
    SourceKind,
)
from recoverpy.lib.storage.service import StorageService
from recoverpy.lib.storage.session import ROLE_PREVIEW, OpenedSource
from recoverpy.lib.storage.topology import Proof, unknown_proof
from recoverpy.lib.text.text_processing import UTF8, TextForm


@dataclass(frozen=True, slots=True)
class _PreviewRequest:
    source: OpenedSource
    block_index: int
    hit: Hit | None
    anchor: bytes | None
    form: TextForm


@dataclass(frozen=True, slots=True)
class _SurroundingsRequest:
    source: OpenedSource
    preview: Preview
    max_blocks: int


# Reads asked by the user: one worker, and only the latest request matters.
_Request = _PreviewRequest | _SurroundingsRequest
_Answer = Preview | Surroundings


def _answer(request: _Request, stop: Event) -> _Answer:
    def cancel_check() -> None:
        if stop.is_set():
            raise ScanCancelled

    if isinstance(request, _PreviewRequest):
        return _read_preview(request, cancel_check)
    return _read_surroundings(request, cancel_check)


def _read_surroundings(
    request: _SurroundingsRequest, cancel_check: Callable[[], None]
) -> Surroundings:
    source, preview = request.source, request.preview
    size = source.info.display_block_size

    def read(first: int, count: int) -> bytes:
        cancel_check()
        return source.read_at(first * size, count * size, cancel_check, role=ROLE_PREVIEW)

    return find_surroundings(
        BlockReader(read, size, source.info.block_count()),
        preview.block_index,
        preview.data,
        preview.form,
        request.max_blocks,
    )


def _read_preview(request: _PreviewRequest, cancel_check: Callable[[], None]) -> Preview:
    info = request.source.info
    offset = request.block_index * info.display_block_size
    data = request.source.read_at(
        offset, info.display_block_size, cancel_check, role=ROLE_PREVIEW
    )
    comparison = None
    if request.hit is not None and request.anchor is not None:
        comparison = compare_hit(request.hit, request.anchor, Capture(offset, data))
    return Preview(
        ticket=0,
        session_id=info.session_id,
        source_id=info.source_id,
        block_index=request.block_index,
        offset=offset,
        data=data,
        comparison=comparison,
        form=request.form,
    )


class _Closer:
    """Waits for every owner of a session to return, then closes it once."""

    def __init__(
        self,
        *,
        handoff: OpenHandoff[OpenedSource] | None,
        source: OpenedSource | None,
        run: ScanRun | None,
        preview: LatestWorker[_Request, _Answer] | None,
        thread_factory: Callable[..., Thread],
    ) -> None:
        self._handoff = handoff
        self._source = source
        self._run = run
        self._preview = preview
        self.error: StorageError | None = None
        self._thread = thread_factory(target=self._close, name="recoverpy-close", daemon=False)
        self._thread.start()

    def _close(self) -> None:
        if self._handoff is not None:
            self._handoff.join()
            self.error = self._handoff.close_error
        if self._run is not None:
            self._run.join()
        if self._preview is not None:
            self._preview.join()
        if self._source is not None:
            self._source.finish_close()
            self.error = self._source.close_error

    @property
    def done(self) -> bool:
        return not self._thread.is_alive()

    def join(self, timeout: float | None = None) -> bool:
        self._thread.join(timeout)
        return self.done


class _SaveJob:
    """One export on its own non-daemon thread; the outcome is immutable."""

    def __init__(
        self,
        run: Callable[[], SaveOutcome],
        thread_factory: Callable[..., Thread],
    ) -> None:
        self._run = run
        self.outcome: SaveOutcome | None = None
        self._thread = thread_factory(target=self._work, name="recoverpy-save", daemon=False)
        self._thread.start()

    def _work(self) -> None:
        self.outcome = self._run()

    @property
    def done(self) -> bool:
        return not self._thread.is_alive()

    def join(self, timeout: float | None = None) -> bool:
        self._thread.join(timeout)
        return self.done


def _close_opened(source: OpenedSource) -> None:
    source.request_close()
    source.finish_close()


class Controller:
    def __init__(
        self,
        storage: StorageService,
        *,
        export: ExportService | None = None,
        topology: TopologyProbe | None = None,
        settings: ScanSettings | None = None,
        budget: RetentionBudget | None = None,
        thread_factory: Callable[..., Thread] = Thread,
    ) -> None:
        self._storage = storage
        self._settings = settings or ScanSettings()
        self._budget = budget or RetentionBudget()
        self._thread_factory = thread_factory
        self._phase = SourcePhase.EMPTY
        self._generation = 0
        self._run_ids = count(1)
        self._handoff: OpenHandoff[OpenedSource] | None = None
        self._source: OpenedSource | None = None
        self.priority = InterfacePriority()
        self._run: ScanRun | None = None
        self._view: ResultView | None = None
        self._run_snapshot: RunSnapshot | None = None
        self._text_form = UTF8
        self._preview_worker: LatestWorker[_Request, _Answer] | None = None
        self._nav_ticket: int | None = None
        self._preview: Preview | None = None
        self._preview_error: StorageError | None = None
        self._around_ticket: int | None = None
        self._surroundings: Surroundings | None = None
        self._closer: _Closer | None = None
        self._open_error: StorageError | None = None
        self._close_error: StorageError | None = None
        self._shutdown = False
        self.selection = Selection()
        self._export = export
        self._topology = topology
        self._save_job: _SaveJob | None = None
        self._save_outcome: SaveOutcome | None = None
        self._discovery_worker: LatestWorker[int, DiscoveryReport] | None = None
        self._discovery_ticket: int | None = None
        self._discovery: DiscoveryReport | None = None

    # ------------------------------------------------------------------ source
    def _can_open(self) -> bool:
        return not self._shutdown and self._phase in (SourcePhase.EMPTY, SourcePhase.FAILED)

    def open_image(self, path: str) -> bool:
        """Start opening an image file; False if another source is active."""
        if not self._can_open():
            return False
        try:
            descriptor = self._storage.describe_image(path, self._generation + 1)
        except StorageError as error:
            self._phase, self._open_error = SourcePhase.FAILED, error
            return False
        return self.open_source(descriptor)

    def open_source(self, descriptor: SourceDescriptor) -> bool:
        """Start opening a discovered or described source (one at a time)."""
        if not self._can_open():
            return False
        self._generation += 1
        self._open_error = self._close_error = None
        self._run_snapshot = None
        self._clear_navigation()
        storage = self._storage
        self._handoff = OpenHandoff(
            lambda: storage.open(descriptor),
            _close_opened,
            thread_factory=self._thread_factory,
        )
        self._phase = SourcePhase.OPENING
        return True

    def close_source(self) -> None:
        """Non-blocking: stop everything, then close on a dedicated worker."""
        if self._phase is SourcePhase.OPENING and self._handoff is not None:
            self._handoff.abandon()
            self._closer = _Closer(
                handoff=self._handoff,
                source=None,
                run=None,
                preview=None,
                thread_factory=self._thread_factory,
            )
            self._handoff = None
            self._phase = SourcePhase.CLOSING
        elif self._phase is SourcePhase.OPEN and self._source is not None:
            if self._run is not None:
                self._run.stop()
            if self._preview_worker is not None:
                self._preview_worker.request_stop()
            self._source.request_close()
            self._closer = _Closer(
                handoff=None,
                source=self._source,
                run=self._run,
                preview=self._preview_worker,
                thread_factory=self._thread_factory,
            )
            self._clear_navigation()
            self._phase = SourcePhase.CLOSING
        elif self._phase is SourcePhase.FAILED:
            self._phase = SourcePhase.EMPTY

    def shutdown(self) -> None:
        """Refuse new work and close the current source (non-blocking)."""
        self._shutdown = True
        if self._run is not None:
            self._run.stop()
        if self._discovery_worker is not None:
            self._discovery_worker.request_stop()
        self.close_source()

    @property
    def idle(self) -> bool:
        """True once no owned worker is alive (safe to exit the process)."""
        if self._phase in (SourcePhase.OPENING, SourcePhase.OPEN):
            return False
        if self._save_job is not None and not self._save_job.done:
            return False
        if self._discovery_worker is not None and self._discovery_worker.alive:
            return False
        return self._closer is None or self._closer.done

    def wait_idle(self, timeout: float | None = None) -> bool:
        """For an outer supervisor only (never the UI thread)."""
        done = True
        for owner in (self._save_job, self._discovery_worker, self._closer):
            if owner is not None:
                done = owner.join(timeout) and done
        return done

    @property
    def has_unsaved_selection(self) -> bool:
        return self.selection.summary().count > 0

    # --------------------------------------------------------------- discovery
    def refresh_sources(self) -> bool:
        """Ask for a new discovery pass (coalesced, off the UI thread)."""
        if self._shutdown:
            return False
        if self._discovery_worker is None:
            storage = self._storage
            self._discovery_worker = LatestWorker(
                lambda generation, _stop: storage.discover(generation),
                name="recoverpy-discovery",
                thread_factory=self._thread_factory,
            )
        self._discovery_ticket = self._discovery_worker.submit(self._generation)
        return self._discovery_ticket is not None

    def _poll_discovery(self) -> None:
        worker = self._discovery_worker
        if worker is None:
            return
        reply = worker.poll()
        if reply is None or reply.ticket != self._discovery_ticket:
            return
        if reply.value is not None:
            self._discovery = reply.value
        elif reply.error is not None:
            self._discovery = DiscoveryReport(self._generation, (), (reply.error,), False)

    # -------------------------------------------------------------------- save
    def save_selection(
        self, directory: str, export_format: ExportFormat, *, consent: str | None = None
    ) -> SaveStart:
        """Start saving the selection into a new file of `directory`.

        For a raw source the destination is proven at every stage; an
        UNKNOWN relation ends with an outcome carrying `confirmation`, to be
        passed back as `consent` once the user accepted that exact evidence.
        """
        if self._export is None or self._shutdown:
            return SaveStart.REFUSED
        if self._save_job is not None and not self._save_job.done:
            return SaveStart.BUSY
        summary = self.selection.summary()
        if summary.count == 0 or summary.source_kind is None:
            return SaveStart.EMPTY
        blocks = self.selection.blocks()
        service = self._export
        attempt: ExportAttempt | None = None
        if summary.source_kind is not SourceKind.IMAGE:
            context = (summary.source_id, summary.version, export_format.value)
            attempt = ExportAttempt(self._prover(blocks[0].session_id, context), consent)
        guard = attempt.guard if attempt is not None else no_guard

        def not_created(detail: str) -> SaveOutcome:
            error = StorageError(ErrorKind.OUTPUT_ERROR, Stage.EXPORT, detail=detail)
            return SaveOutcome(
                SaveKind.NOT_CREATED, export_format, 0, 0, None, summary.version, error
            )

        def run() -> SaveOutcome:
            try:
                outcome = service.save(
                    directory,
                    blocks,
                    export_format,
                    selection_version=summary.version,
                    guard=guard,
                )
            except ExportRefused:
                outcome = not_created("refused")
            except Exception as failure:  # noqa: BLE001 - worker boundary, typed below
                outcome = not_created(type(failure).__name__)
            if (
                attempt is not None
                and outcome.error is not None
                and outcome.error.kind is ErrorKind.CONSENT_REQUIRED
            ):
                outcome = replace(outcome, confirmation=attempt.confirmation)
            return outcome

        self._save_outcome = None
        self._save_job = _SaveJob(run, self._thread_factory)
        return SaveStart.STARTED

    def _prover(
        self, session_id: int, context: tuple[object, ...]
    ) -> Callable[[int | None], Proof]:
        """Fresh proof per call, on the save worker (never the UI thread)."""
        topology = self._topology
        source = self._source
        identity = (
            source.info.baseline.identity
            if source is not None and source.info.session_id == session_id
            else None
        )
        bound = (*context, session_id, identity)

        def prove(parent: int | None) -> Proof:
            if topology is None:
                return unknown_proof(bound, "no_topology_probe")
            if identity is None:
                return unknown_proof(bound, "source_closed")
            if parent is None:
                return unknown_proof(bound, "no_pinned_directory")
            return topology.prove(identity, parent, bound)

        return prove

    def _poll_save(self) -> None:
        job = self._save_job
        if job is None or not job.done:
            return
        self._save_job = None
        outcome = job.outcome
        self._save_outcome = outcome
        if (
            outcome is not None
            and outcome.kind is SaveKind.SAVED
            and outcome.selection_version == self.selection.summary().version
        ):
            self.selection.clear()

    # ------------------------------------------------------------------ search
    @staticmethod
    def query_problem(text: str, encoding: Encoding = Encoding.UTF8) -> str | None:
        """User message explaining why `text` cannot be searched, else None."""
        try:
            parse_query(text, encoding)
        except QueryError as error:
            return error.problem.value
        return None

    def start_search(
        self,
        text: str,
        *,
        encoding: Encoding = Encoding.UTF8,
        ignore_case: bool = False,
        skip_unreadable: bool = False,
    ) -> bool:
        """Parse and start a search. Raises QueryError for an invalid query.

        `skip_unreadable` is the user's explicit choice after a read error
        (single-line queries only, see `can_skip_unreadable`)."""
        query: SearchQuery = parse_query(text, encoding, ignore_case=ignore_case)
        source = self._source
        if self._phase is not SourcePhase.OPEN or source is None or self._shutdown:
            return False
        if source.health is not HealthState.VALID:
            return False
        if self._run is not None and (self._run.thread_alive or not self._run_terminal()):
            return False
        self._run = ScanRun(
            source,
            query,
            run_id=next(self._run_ids),
            settings=self._settings,
            budget=self._budget,
            skip_unreadable=skip_unreadable,
            give_way=self.priority.give_way,
            thread_factory=self._thread_factory,
        )
        self._run_snapshot = None
        self._text_form = TextForm(encoding.codec, encoding.unit)
        self._view = ResultView(
            self._run.pipe, self._text_form, source.info.display_block_size
        )
        self._run.start()
        return True

    def can_skip_unreadable(self) -> bool:
        """True when the last search, a normal single-line search, failed on a
        read error of the media: it may then be started again skipping
        unreadable ranges."""
        run, snapshot = self._run, self._run_snapshot
        if run is None or run.query.lines or snapshot is None or snapshot.run_id != run.run_id:
            return False
        if snapshot.state is not ScanState.FAILED or snapshot.unreadable is not None:
            return False
        return snapshot.error is not None and snapshot.error.kind is ErrorKind.READ_ERROR

    def _run_terminal(self) -> bool:
        return self._run_snapshot is not None and self._run_snapshot.state.terminal

    def pause(self) -> None:
        if self._run is not None:
            self._run.pause()

    def resume(self) -> None:
        if self._run is not None:
            self._run.resume()

    def stop(self) -> None:
        if self._run is not None:
            self._run.stop()

    def release_results(self, retention_epoch: int) -> bool:
        """Release the displayed lot after explicit user confirmation."""
        if self._run is None:
            return False
        return self._run.pipe.discard_lot(retention_epoch, confirmed=True)

    def show_results(self, words: str, *, grouped: bool) -> None:
        """Keep the results that hold these words; count identical ones once."""
        if self._view is not None:
            self._view.show(words, grouped=grouped)

    def results(self, number: int) -> ViewPage | None:
        """A page of the results to show; `page` has them all."""
        return None if self._view is None else self._view.page(number)

    def page(self, number: int, page_size: int = 200) -> ResultPage | None:
        return None if self._run is None else self._run.pipe.page(number, page_size)

    # -------------------------------------------------------------- navigation
    def request_preview(self, block_index: int, hit: Hit | None = None) -> int | None:
        """Ask for one block; only the latest request is served."""
        source, worker = self._readable_source(), self._preview_worker
        if source is None or worker is None:
            return None
        if type(block_index) is not int or not 0 <= block_index < source.info.block_count():
            return None
        anchor = self._run.query.matched(hit) if self._run is not None and hit is not None else None
        if hit is not None:
            self._text_form = self._text_form.aligned_to(hit.offset)
        ticket = worker.submit(_PreviewRequest(source, block_index, hit, anchor, self._text_form))
        self._clear_navigation()
        self._nav_ticket = ticket
        return ticket

    def _readable_source(self) -> OpenedSource | None:
        """The source, if a block may be read from it now."""
        source, run = self._source, self._run
        if self._phase is not SourcePhase.OPEN or source is None:
            return None
        if source.health is not HealthState.VALID:
            return None
        if run is not None and run.pipe.stop_requested and run.thread_alive:
            return None  # a stopped scan must really return before new reads
        return source

    def request_surroundings(self) -> bool:
        """Look for the blocks of text around the one shown now."""
        source, worker, preview = self._readable_source(), self._preview_worker, self._preview
        if source is None or worker is None or preview is None:
            return False
        room = max(1, self.selection.room(source.info.display_block_size, preview.session_id))
        self._surroundings = None
        self._around_ticket = worker.submit(_SurroundingsRequest(source, preview, room))
        return self._around_ticket is not None

    def add_preview_to_selection(self, *, replace: bool = False) -> AddResult:
        preview = self._preview
        if preview is None:
            return AddResult.UNAVAILABLE
        return self._select(preview.block_index, (preview.data,), replace=replace)

    def add_surroundings_to_selection(self, *, replace: bool = False) -> AddResult:
        """Select the blocks found around the one shown now: all, or none."""
        around = self._surroundings
        if around is None:
            return AddResult.UNAVAILABLE
        return self._select(around.first, around.blocks, replace=replace)

    def _select(self, first: int, blocks: tuple[bytes, ...], *, replace: bool) -> AddResult:
        """Add consecutive blocks read with, or around, the current preview."""
        preview, source = self._preview, self._source
        if preview is None or source is None or source.health is not HealthState.VALID:
            return AddResult.UNAVAILABLE
        if preview.session_id != source.info.session_id:
            return AddResult.UNAVAILABLE
        size = source.info.display_block_size
        return self.selection.add_all(
            [
                SelectedBlock(
                    session_id=preview.session_id,
                    source_id=preview.source_id,
                    block_index=index,
                    offset=index * size,
                    data=data,
                    source_kind=source.info.kind,
                    form=preview.form,
                )
                for index, data in enumerate(blocks, first)
            ],
            replace=replace,
        )

    def preview_is_selected(self) -> bool:
        """True when the block shown now is in the selection (same session)."""
        preview = self._preview
        return preview is not None and self.selection.contains(
            preview.session_id, preview.block_index
        )

    def remove_preview_from_selection(self) -> bool:
        """Drop the block shown now from the selection; refused while saving."""
        if self._save_job is not None or not self.preview_is_selected():
            return False
        preview = self._preview
        return preview is not None and self.selection.remove((preview.block_index,))

    def surroundings_are_selected(self) -> bool:
        """True when all the blocks found around the one shown now are selected."""
        preview, around = self._preview, self._surroundings
        if preview is None or around is None:
            return False
        return all(self.selection.contains(preview.session_id, i) for i in around.indexes)

    def remove_surroundings_from_selection(self) -> bool:
        """Drop these blocks from the selection; refused while saving."""
        if self._save_job is not None or not self.surroundings_are_selected():
            return False
        around = self._surroundings
        return around is not None and self.selection.remove(around.indexes)

    def discard_selection(self) -> bool:
        """Forget every selected block (the user confirmed); refused while saving."""
        if self._save_job is not None:
            return False
        self.selection.clear()
        return True

    def _clear_navigation(self) -> None:
        self._nav_ticket = None
        self._preview = None
        self._preview_error = None
        self._around_ticket = None
        self._surroundings = None

    # -------------------------------------------------------------------- poll
    def poll(self) -> ControllerSnapshot:
        """Advance owned state machines without blocking (UI timer)."""
        self._poll_opening()
        self._poll_closing()
        self._poll_discovery()
        self._poll_save()
        source = self._source
        health = source.health if source is not None else None
        if self._run is not None:
            if health is not None and health is not HealthState.VALID:
                self._run.stop()
            self._run_snapshot = self._run.poll()
        if self._view is not None:
            self._view.advance()
        if health is not None and health is not HealthState.VALID:
            # Health is published before (and regardless of) preview freshness.
            if self._preview_worker is not None:
                self._preview_worker.invalidate()
            self._clear_navigation()
        self._poll_preview()
        worker = self._preview_worker
        return ControllerSnapshot(
            phase=self._phase,
            generation=self._generation,
            source=source.info if source is not None else None,
            health=health,
            run=self._run_snapshot,
            preview=self._preview,
            preview_pending=self._nav_ticket is not None and self._preview is None
            and self._preview_error is None and worker is not None and worker.busy,
            selection=self.selection.summary(),
            open_error=self._open_error,
            preview_error=self._preview_error,
            surroundings=self._surroundings,
            close_error=self._close_error,
            discovery=self._discovery,
            discovering=self._discovery_worker is not None and self._discovery_worker.busy,
            saving=self._save_job is not None,
            save_outcome=self._save_outcome,
        )

    def _poll_opening(self) -> None:
        handoff = self._handoff
        if self._phase is not SourcePhase.OPENING or handoff is None:
            return
        state = handoff.state
        if state is HandoffState.FAILED:
            self._handoff = None
            self._phase, self._open_error = SourcePhase.FAILED, handoff.error
        elif state is HandoffState.READY:
            source = handoff.claim()
            self._handoff = None
            if source is None:
                return
            self._source = source
            self._phase = SourcePhase.OPEN
            try:
                self._preview_worker = LatestWorker(
                    _answer, name="recoverpy-preview", thread_factory=self._thread_factory
                )
            except BaseException:
                # The controller owns the session now: close it, never orphan it.
                self.close_source()
                raise

    def _poll_closing(self) -> None:
        closer = self._closer
        if self._phase is not SourcePhase.CLOSING or closer is None or not closer.done:
            return
        self._close_error = closer.error
        self._closer = None
        self._source = None
        self._preview_worker = None
        self._phase = SourcePhase.EMPTY
        if self._run_snapshot is not None and not self._run_snapshot.state.terminal:
            self._run_snapshot = self._run.poll() if self._run is not None else None
        self._run = None
        self._view = None

    def _poll_preview(self) -> None:
        worker = self._preview_worker
        if worker is None:
            return
        reply = worker.poll()
        if reply is None or reply.ticket not in (self._nav_ticket, self._around_ticket):
            return
        if reply.error is not None:
            self._preview_error = reply.error
        elif isinstance(reply.value, Preview):
            self._preview = replace(reply.value, ticket=reply.ticket)
        else:
            self._surroundings = reply.value

    # ------------------------------------------------------------------ status
    @property
    def phase(self) -> SourcePhase:
        return self._phase

    @property
    def run_state(self) -> ScanState | None:
        return None if self._run_snapshot is None else self._run_snapshot.state
