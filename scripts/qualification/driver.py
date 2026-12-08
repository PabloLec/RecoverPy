"""Drive the real RecoverPy controller step by step, for qualification scripts.

`AppDriver` wraps the production `Controller` with one method per user
action (open, search, preview, select, save). Each method waits for the
controller to settle and raises `StepFailed` with a readable message when
the outcome is not the expected one, so scenarios read as a list of steps.
Nothing here is shipped in the package.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Self

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.application.models import SaveStart, SourcePhase
from recoverpy.lib.export.models import AddResult, ExportFormat, SaveOutcome
from recoverpy.lib.search.models import Hit, ScanState
from recoverpy.lib.storage.errors import StorageError
from recoverpy.lib.storage.models import SourceDescriptor
from recoverpy.lib.storage.session import OpenedSource

DEFAULT_TIMEOUT = 60.0
POLL_INTERVAL = 0.02


class StepFailed(AssertionError):
    """A qualification step did not produce the expected outcome."""


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise StepFailed(message)


def wait_for(condition: Callable[[], bool], step: str, timeout: float = DEFAULT_TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise StepFailed(f"timed out: {step}")
        time.sleep(POLL_INTERVAL)


def production_controller(platform: str, *, show_loop_devices: bool = False) -> Controller:
    """The controller `recoverpy` builds on `platform`.

    Linux hides loop devices from the default list; a qualification fixture
    attached as a loop device needs them shown, nothing else changes.
    """
    if platform.startswith("linux") and show_loop_devices:
        from recoverpy.lib.export.service import ExportService
        from recoverpy.lib.platforms.image import ImageBackend
        from recoverpy.lib.platforms.linux.device import LinuxBlockBackend
        from recoverpy.lib.platforms.linux.proof import LinuxStorageProof
        from recoverpy.lib.platforms.posix import PosixDestination
        from recoverpy.lib.storage.service import StorageService

        image = ImageBackend()
        devices = LinuxBlockBackend(include_all=True)
        storage = StorageService({image.name: image, devices.name: devices}, image_backend=image)
        return Controller(
            storage, export=ExportService(PosixDestination()), topology=LinuxStorageProof()
        )
    from recoverpy.bootstrap import build_controller

    return build_controller(platform)


class AppDriver:
    """One user session of the application, driven programmatically."""

    def __init__(self, controller: Controller) -> None:
        self._controller = controller
        self._sources: tuple[SourceDescriptor, ...] | None = None

    @classmethod
    def for_platform(cls, platform: str, *, show_loop_devices: bool = False) -> AppDriver:
        return cls(production_controller(platform, show_loop_devices=show_loop_devices))

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self._controller.shutdown()
        self._controller.wait_idle(30)

    @property
    def controller(self) -> Controller:
        return self._controller

    # ----------------------------------------------------------- sources
    def sources(self) -> tuple[SourceDescriptor, ...]:
        """The source list, discovered once per session.

        A new discovery makes every earlier descriptor stale, exactly as
        refreshing the list does in the application.
        """
        if self._sources is None:
            expect(self._controller.refresh_sources(), "discovery refused")
            wait_for(lambda: self._controller.poll().discovery is not None, "discovery")
            report = self._controller.poll().discovery
            assert report is not None
            self._sources = report.sources
        return self._sources

    def source(self, matches: Callable[[SourceDescriptor], bool], what: str) -> SourceDescriptor:
        found = [source for source in self.sources() if matches(source)]
        expect(len(found) == 1, f"{what}: {len(found)} matching sources")
        return found[0]

    def open_image(self, path: Path) -> None:
        expect(self._controller.open_image(str(path)), "image open refused")
        self._wait_opened()

    def open(self, descriptor: SourceDescriptor) -> None:
        expect(self._controller.open_source(descriptor), "open refused")
        self._wait_opened()

    def open_refusal(self, descriptor: SourceDescriptor) -> StorageError:
        """Open a source that must be refused; return the reported error."""
        expect(self._controller.open_source(descriptor), "open not started")
        self._wait_not_opening()
        error = self._controller.poll().open_error
        expect(error is not None, "the open was not refused")
        assert error is not None
        self._controller.close_source()
        return error

    def close(self) -> None:
        self._controller.close_source()
        wait_for(lambda: self._controller.poll().phase is SourcePhase.EMPTY, "close")

    @contextmanager
    def direct_reader(self, descriptor: SourceDescriptor) -> Iterator[OpenedSource]:
        """A session opened by the storage service, for byte comparisons."""
        source = self._controller._storage.open(descriptor)  # qualification only
        try:
            yield source
        finally:
            source.request_close()
            source.finish_close()

    def _wait_not_opening(self) -> None:
        wait_for(lambda: self._controller.poll().phase is not SourcePhase.OPENING, "open")

    def _wait_opened(self) -> None:
        self._wait_not_opening()
        snapshot = self._controller.poll()
        expect(snapshot.phase is SourcePhase.OPEN, f"open failed: {snapshot.open_error}")

    # ------------------------------------------------------------ search
    def search(self, query: str, timeout: float = 300.0) -> list[Hit]:
        """Run a whole scan and return every hit, in offset order."""
        expect(self._controller.start_search(query), "search refused")
        wait_for(self._scan_finished, "scan", timeout)
        run = self._controller.poll().run
        expect(run is not None and run.state is ScanState.COMPLETED, "scan did not complete")
        hits: list[Hit] = []
        number = 0
        while (page := self._controller.page(number)) is not None and page.rows:
            hits.extend(page.rows)
            number += 1
        return sorted(hits, key=lambda hit: hit.offset)

    def _scan_finished(self) -> bool:
        run = self._controller.poll().run
        return run is not None and run.state.terminal

    # ------------------------------------------------- preview and select
    def preview(self, hit: Hit) -> bytes:
        """Load the block of `hit` and return its bytes."""
        ticket = self._controller.request_preview(hit.block_index, hit)
        expect(ticket is not None, "preview refused")
        wait_for(self._preview_loaded(ticket), "preview")
        preview = self._controller.poll().preview
        assert preview is not None
        return preview.data

    def _preview_loaded(self, ticket: int | None) -> Callable[[], bool]:
        def loaded() -> bool:
            preview = self._controller.poll().preview
            return preview is not None and preview.ticket == ticket

        return loaded

    def select(self) -> None:
        """Add the previewed block to the selection."""
        expect(self._controller.add_preview_to_selection() is AddResult.ADDED, "add refused")

    # -------------------------------------------------------------- save
    def save(self, folder: Path, *, consent: str | None = None) -> SaveOutcome:
        """Save the selection as exact bytes into `folder`; return the outcome."""
        previous = self._controller.poll().save_outcome
        started = self._controller.save_selection(str(folder), ExportFormat.BINARY, consent=consent)
        expect(started is SaveStart.STARTED, f"save not started: {started}")
        wait_for(self._new_outcome(previous), "save")
        outcome = self._controller.poll().save_outcome
        assert outcome is not None
        return outcome

    def _new_outcome(self, previous: SaveOutcome | None) -> Callable[[], bool]:
        def arrived() -> bool:
            outcome = self._controller.poll().save_outcome
            return outcome is not None and outcome is not previous

        return arrived
