"""Storage service: discovery aggregation and the open handoff (§25.3, §26.2).

Backends are injected by bootstrap; this module never imports a platform.
`open` runs on a worker. On success, ownership of the native transport moves
to a new `OpenedSource` exactly once; if anything fails before that, the
transport is closed here and the original error is kept.
"""

from __future__ import annotations

from collections.abc import Mapping
from itertools import count
from threading import Lock

from recoverpy.lib.storage.contracts import (
    OpenedTransport,
    PathDescriber,
    StorageBackend,
)
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.models import DiscoveryReport, OpenedInfo, SourceDescriptor
from recoverpy.lib.storage.session import OpenedSource


class StorageService:
    def __init__(
        self,
        backends: Mapping[str, StorageBackend],
        *,
        image_backend: PathDescriber | None = None,
    ) -> None:
        self._backends = dict(backends)
        self._image_backend = image_backend
        self._session_ids = count(1)
        self._ids_lock = Lock()

    @property
    def backend_names(self) -> tuple[str, ...]:
        return tuple(self._backends)

    def describe_image(self, path: str, generation: int) -> SourceDescriptor:
        """Descriptor for an image path typed by the user (no I/O)."""
        if self._image_backend is None:
            raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.DISCOVER, detail="no images")
        return self._image_backend.describe(path, generation)

    def discover(self, generation: int) -> DiscoveryReport:
        """Merge every discovering backend; one failing backend is reported,
        it does not hide the others."""
        sources: list[SourceDescriptor] = []
        errors: list[StorageError] = []
        complete = True
        for backend in self._backends.values():
            try:
                report = backend.discover(generation)
            except StorageError as error:
                errors.append(error)
                complete = False
                continue
            sources.extend(report.sources)
            errors.extend(report.errors)
            complete = complete and report.complete
        return DiscoveryReport(generation, tuple(sources), tuple(errors), complete)

    def open(self, descriptor: SourceDescriptor) -> OpenedSource:
        backend = self._backends.get(descriptor.backend)
        if backend is None:
            raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail="no backend")
        opened = backend.open(descriptor)
        try:
            return self._adopt(descriptor, opened)
        except BaseException:
            try:
                opened.transport.close()
            except (StorageError, OSError):
                pass  # keep the primary error
            raise

    def _adopt(self, descriptor: SourceDescriptor, opened: OpenedTransport) -> OpenedSource:
        with self._ids_lock:
            session_id = next(self._session_ids)
        info = OpenedInfo(
            session_id=session_id,
            source_id=descriptor.source_id,
            kind=opened.kind,
            view=opened.view,
            display_block_size=opened.display_block_size,
            baseline=opened.baseline,
            logical_sector_size=opened.logical_sector_size,
            physical_sector_size=opened.physical_sector_size,
        )
        if info.display_block_size <= 0:
            raise StorageError(ErrorKind.INVALID_GEOMETRY, Stage.OPEN, detail="block size")
        return OpenedSource(info, opened.transport)
