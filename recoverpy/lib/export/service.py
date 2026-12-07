"""Save the selection to a new file (reference §21.3).

Runs on a worker. The selection is never cleared here: the caller resets it
only after a SAVED outcome. Nothing is ever deleted after a failure.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime

from recoverpy.lib.export.contracts import Destination, Guard, WriteReport, no_guard
from recoverpy.lib.export.models import (
    ExportFormat,
    SaveKind,
    SaveOutcome,
    SelectedBlock,
)
from recoverpy.lib.export.policy import output_name, render
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError

MAX_NAME_ATTEMPTS = 8


class ExportService:
    def __init__(
        self,
        destination: Destination,
        *,
        clock: Callable[[], datetime] = datetime.now,
        token: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._destination = destination
        self._clock = clock
        self._token = token

    def save(
        self,
        directory: str,
        blocks: Sequence[SelectedBlock],
        export_format: ExportFormat,
        *,
        selection_version: int,
        cancelled: Callable[[], bool] = lambda: False,
        guard: Guard = no_guard,
    ) -> SaveOutcome:
        """Raises ExportRefused (before creating anything) for invalid requests."""
        data = render(blocks, export_format)
        report = WriteReport(created=False, written=0, path=None)
        for _ in range(MAX_NAME_ATTEMPTS):
            if cancelled():
                break
            name = output_name(export_format, self._clock(), self._token())
            report = self._destination.write_new(directory, name, data, cancelled, guard)
            if not report.collision:
                break
        if report.collision:
            report = WriteReport(
                False, 0, None, StorageError(ErrorKind.OUTPUT_ERROR, Stage.EXPORT, detail="name taken")
            )
        elif not report.created and report.error is None and cancelled():
            report = WriteReport(False, 0, None, StorageError(ErrorKind.CANCELLED, Stage.EXPORT))
        if not report.created:
            kind = SaveKind.NOT_CREATED
        elif report.written < len(data):
            kind = SaveKind.PARTIAL
        elif report.error is not None or report.path is None:
            kind = SaveKind.COMPLETE_UNCONFIRMED
        else:
            kind = SaveKind.SAVED
        return SaveOutcome(
            kind=kind,
            format=export_format,
            expected=len(data),
            written=report.written,
            path=report.path,
            selection_version=selection_version,
            error=report.error,
        )
