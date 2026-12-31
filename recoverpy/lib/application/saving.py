"""Saves the selection, one file at a time, on its own thread.

From a device, the destination is proven distinct at every stage of the save
(`consent.py`); from an image file there is nothing to prove.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from threading import Thread

from recoverpy.lib.application.consent import ExportAttempt
from recoverpy.lib.application.models import SaveStart
from recoverpy.lib.export.contracts import no_guard
from recoverpy.lib.export.models import (
    ExportFormat,
    SaveKind,
    SaveOutcome,
    SelectionSummary,
)
from recoverpy.lib.export.policy import ExportRefused
from recoverpy.lib.export.selection import Selection
from recoverpy.lib.export.service import ExportService
from recoverpy.lib.storage.contracts import TopologyProbe
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.models import SourceKind
from recoverpy.lib.storage.session import OpenedSource
from recoverpy.lib.storage.topology import Proof, unknown_proof


class _Job:
    """One export on its own non-daemon thread; the outcome is immutable."""

    def __init__(
        self, run: Callable[[], SaveOutcome], thread_factory: Callable[..., Thread]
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


class Saver:
    """Owned by the controller; `poll` publishes the outcome of the last save."""

    def __init__(
        self,
        export: ExportService | None,
        topology: TopologyProbe | None,
        thread_factory: Callable[..., Thread],
    ) -> None:
        self._export = export
        self._topology = topology
        self._thread_factory = thread_factory
        self._job: _Job | None = None
        self.outcome: SaveOutcome | None = None

    @property
    def saving(self) -> bool:
        """True until `poll` has published the outcome."""
        return self._job is not None

    @property
    def done(self) -> bool:
        """True when no thread writes."""
        return self._job is None or self._job.done

    def join(self, timeout: float | None = None) -> bool:
        return self._job is None or self._job.join(timeout)

    def start(
        self,
        selection: Selection,
        source: OpenedSource | None,
        directory: str,
        export_format: ExportFormat,
        *,
        consent: str | None,
    ) -> SaveStart:
        service = self._export
        if service is None:
            return SaveStart.REFUSED
        if not self.done:
            return SaveStart.BUSY
        summary = selection.summary()
        if summary.count == 0:
            return SaveStart.EMPTY
        blocks = selection.blocks()
        attempt = None
        if summary.source_kind is not SourceKind.IMAGE:
            session_id = blocks[0].session_id
            attempt = ExportAttempt(
                self._prover(source, session_id, summary, export_format), consent
            )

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
                    guard=attempt.guard if attempt is not None else no_guard,
                )
            except ExportRefused:
                return not_created("refused")
            except Exception as failure:  # noqa: BLE001 - worker boundary, typed below
                return not_created(type(failure).__name__)
            error = outcome.error
            if attempt and error is not None and error.kind is ErrorKind.CONSENT_REQUIRED:
                return replace(outcome, confirmation=attempt.confirmation)
            return outcome

        self.outcome = None
        self._job = _Job(run, self._thread_factory)
        return SaveStart.STARTED

    def _prover(
        self,
        source: OpenedSource | None,
        session_id: int,
        summary: SelectionSummary,
        export_format: ExportFormat,
    ) -> Callable[[int | None], Proof]:
        """Fresh proof per call, on the save thread (never the UI thread)."""
        topology = self._topology
        identity = None
        if source is not None and source.info.session_id == session_id:
            identity = source.info.baseline.identity
        bound = (summary.source_id, summary.version, export_format.value, session_id, identity)

        def prove(parent: int | None) -> Proof:
            if topology is None:
                return unknown_proof(bound, "no_topology_probe")
            if identity is None:
                return unknown_proof(bound, "source_closed")
            if parent is None:
                return unknown_proof(bound, "no_pinned_directory")
            return topology.prove(identity, parent, bound)

        return prove

    def poll(self, selection: Selection) -> None:
        """Publish the outcome; what was saved leaves the selection."""
        job = self._job
        if job is None or not job.done:
            return
        self._job = None
        outcome = self.outcome = job.outcome
        if (
            outcome is not None
            and outcome.kind is SaveKind.SAVED
            and outcome.selection_version == selection.summary().version
        ):
            selection.clear()
