"""The end of a source: closed once, after everything that reads it."""

from __future__ import annotations

from collections.abc import Callable
from threading import Thread

from recoverpy.lib.application.reading import Answer, Request
from recoverpy.lib.application.workers import LatestWorker, OpenHandoff
from recoverpy.lib.search.engine import ScanRun
from recoverpy.lib.storage.errors import StorageError
from recoverpy.lib.storage.session import OpenedSource


def close_opened(source: OpenedSource) -> None:
    source.request_close()
    source.finish_close()


class SourceCloser:
    """Waits for every owner of a session to return, then closes it once."""

    def __init__(
        self,
        *,
        handoff: OpenHandoff[OpenedSource] | None,
        source: OpenedSource | None,
        run: ScanRun | None,
        preview: LatestWorker[Request, Answer] | None,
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
