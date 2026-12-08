"""End-to-end TUI tests on a real temporary disk image (no mock, no device)."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from textual.widgets import Button, RichLog, TextArea

from recoverpy.bootstrap import build_controller
from recoverpy.lib.application.models import EnvironmentAdvice, SourcePhase
from recoverpy.lib.export.models import SaveKind
from recoverpy.lib.search.models import ScanState
from recoverpy.ui.app import NO_RAW_DEVICES_MESSAGE, RecoverpyApp
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.screens.screen_result import ResultScreen
from recoverpy.ui.screens.screen_save import SaveScreen
from recoverpy.ui.screens.screen_search import SearchScreen

BLOCK = 512
NEEDLE = b"Lorem ipsum dolor"


def _image(tmp_path: Path, payload: bytes = NEEDLE, at_block: int = 3) -> Path:
    data = bytearray(b"\x00" * (BLOCK * 8))
    start = at_block * BLOCK + 10
    data[start : start + len(payload)] = payload
    path = tmp_path / "disk.img"
    path.write_bytes(bytes(data))
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def _until(pilot, condition: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        await pilot.pause(0.05)


def _app(image: Path | None = None) -> RecoverpyApp:
    return RecoverpyApp(build_controller(), initial_image=str(image) if image else None)


async def _start_search(pilot, text: str = "Lorem ipsum") -> SearchScreen:
    app = pilot.app
    app.screen.query_one("#search-input", TextArea).load_text(text)
    await pilot.pause()
    await pilot.press("ctrl+s")
    await _until(pilot, lambda: isinstance(app.screen, SearchScreen))
    screen = app.screen
    await _until(pilot, lambda: screen._run is not None and screen._run.state.terminal)
    return screen


async def _open_first_result(pilot) -> ResultScreen:
    app = pilot.app
    await _until(pilot, lambda: app.screen._result_list.selected_hit() is not None)
    await pilot.press("o")
    await _until(pilot, lambda: isinstance(app.screen, ResultScreen))
    screen = app.screen
    await _until(pilot, lambda: screen._preview is not None)
    return screen


async def _choose_folder(pilot, folder: Path) -> None:
    app = pilot.app
    await pilot.press("e")
    await _until(pilot, lambda: isinstance(app.screen, PathPickerScreen))
    app.screen.dismiss(str(folder))
    await _until(pilot, lambda: isinstance(app.screen, SaveScreen))
    await pilot.pause()


@pytest.mark.asyncio
async def test_full_workflow_saves_exact_text_and_never_writes_the_source(tmp_path):
    image = _image(tmp_path)
    before = _digest(image)
    out = tmp_path / "out"
    out.mkdir()
    app = _app(image)
    async with app.run_test(size=(120, 40)) as pilot:
        search = await _start_search(pilot)
        assert search._run.state is ScanState.COMPLETED
        assert search._run.counters.admitted == 1
        result = await _open_first_result(pilot)
        assert result._block_index == 3
        await pilot.press("a")
        await _until(pilot, lambda: app.controller.selection.summary().count == 1)
        await pilot.press("s")
        await _until(pilot, lambda: isinstance(app.screen, SaveScreen))
        await _choose_folder(pilot, out)
        await pilot.press("s")
        await _until(pilot, lambda: app.screen.name == "save-modal")
        outcome = app.controller.poll().save_outcome
        assert outcome is not None and outcome.kind is SaveKind.SAVED
        assert app.controller.selection.summary().count == 0
    files = list(out.iterdir())
    assert len(files) == 1 and files[0].suffix == ".txt"
    assert NEEDLE.decode() in files[0].read_text(encoding="utf-8")
    assert _digest(image) == before
    assert app.controller.wait_idle(5) and app.controller.idle


@pytest.mark.asyncio
async def test_double_save_creates_a_single_file(tmp_path):
    image = _image(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    app = _app(image)
    async with app.run_test(size=(120, 40)) as pilot:
        await _start_search(pilot)
        await _open_first_result(pilot)
        await pilot.press("a")
        await pilot.press("s")
        await _until(pilot, lambda: isinstance(app.screen, SaveScreen))
        await _choose_folder(pilot, out)
        save = app.screen
        save.query_one("#save-button", Button).press()
        save.query_one("#save-button", Button).press()
        await save.action_save()
        await _until(pilot, lambda: app.screen.name == "save-modal")
        await _until(pilot, lambda: app.focused is not None and app.focused.id == "ok-button")
    assert len(list(out.iterdir())) == 1


@pytest.mark.asyncio
async def test_save_is_unavailable_with_an_empty_selection(tmp_path):
    app = _app(_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await _start_search(pilot)
        result = await _open_first_result(pilot)
        assert result.query_one("#save-button", Button).disabled
        await pilot.press("s")
        await pilot.pause()
        assert isinstance(app.screen, ResultScreen)


@pytest.mark.asyncio
async def test_recovered_control_sequences_are_never_rendered(tmp_path):
    payload = b"Lorem ipsum \x1b[31mred\x1b]0;title\x07 \xe2\x80\xae evil"
    app = _app(_image(tmp_path, payload))
    async with app.run_test(size=(120, 40)) as pilot:
        await _start_search(pilot)
        result = await _open_first_result(pilot)
        rendered = "\n".join(line.text for line in result.query_one(RichLog).lines)
        assert "red" in rendered
        assert "\x1b" not in rendered and "\x07" not in rendered
        assert "\u202e" not in rendered


@pytest.mark.asyncio
async def test_unreadable_image_reports_and_stays_on_the_first_screen(tmp_path):
    app = _app(tmp_path / "missing.img")
    async with app.run_test(size=(120, 40)) as pilot:
        app.screen.query_one("#search-input", TextArea).load_text("Lorem")
        await pilot.pause()
        await pilot.press("ctrl+s")
        await pilot.pause(0.3)
        assert app.screen.name == "params"
        assert app.controller.poll().source is None


@pytest.mark.asyncio
async def test_back_closes_the_source_and_allows_a_new_search(tmp_path):
    image = _image(tmp_path)
    app = _app(image)
    async with app.run_test(size=(120, 40)) as pilot:
        await _start_search(pilot)
        await pilot.press("b")
        await _until(pilot, lambda: app.screen.name == "params")
        await _until(pilot, lambda: app.controller.poll().phase is SourcePhase.EMPTY)
        search = await _start_search(pilot)
        assert search._run.counters.admitted == 1


@pytest.mark.asyncio
async def test_quit_with_unsaved_selection_asks_first_then_waits_for_workers(tmp_path):
    app = _app(_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await _start_search(pilot)
        await _open_first_result(pilot)
        await pilot.press("a")
        await pilot.press("ctrl+q")
        await _until(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.screen, ResultScreen)
        await pilot.press("ctrl+q")
        await _until(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.click("#confirm-button")
        await _until(pilot, lambda: app.controller.idle)
    assert app.return_code in (None, 0)


@pytest.mark.asyncio
async def test_environment_advice_is_a_notice_never_a_blocking_modal(tmp_path):
    advice = EnvironmentAdvice(platform="linux", raw_devices_supported=False, elevated=False)
    app = RecoverpyApp(build_controller(), advice=advice)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert app.screen.name == "params"
        assert any(n.message == NO_RAW_DEVICES_MESSAGE for n in app._notifications)


@pytest.mark.asyncio
async def test_keyboard_help_is_idempotent(tmp_path):
    app = _app()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("f1")
        await _until(pilot, lambda: app.screen.name == "keyboard-help-modal")
        await app.action_show_keyboard_help()
        await pilot.pause()
        assert app.screen.name == "keyboard-help-modal"
        await pilot.click("#ok-button")
        await _until(pilot, lambda: app.screen.name == "params")


@pytest.mark.asyncio
async def test_raw_source_save_asks_consent_for_the_exact_evidence(tmp_path):
    from recoverpy.lib.storage.topology import Relation
    from tests.raw_fakes import raw_controller

    controller, probe = raw_controller(tmp_path, Relation.UNKNOWN)
    out = tmp_path / "out"
    out.mkdir()
    app = RecoverpyApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.open_save()
        await _until(pilot, lambda: isinstance(app.screen, SaveScreen))
        await _choose_folder(pilot, out)
        await pilot.press("s")
        await _until(pilot, lambda: isinstance(app.screen, ConfirmModal))
        assert list(out.iterdir()) == []  # nothing created before the consent
        await pilot.click("#confirm-button")
        await _until(pilot, lambda: app.screen.name == "save-modal")
        await _until(pilot, lambda: app.focused is not None and app.focused.id == "ok-button")
    assert len(list(out.iterdir())) == 1
    assert len(probe.calls) >= 3  # first attempt, then precreate + prewrite


def test_refused_open_on_macos_mentions_privacy_settings_as_a_possibility():
    from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
    from recoverpy.ui.app import MACOS_PRIVACY_HINT

    denied = StorageError(ErrorKind.ACCESS_DENIED, Stage.OPEN)
    busy = StorageError(ErrorKind.BUSY, Stage.OPEN)
    for platform, error, hinted in [
        ("darwin", denied, True),
        ("darwin", busy, False),
        ("linux", denied, False),
    ]:
        advice = EnvironmentAdvice(platform=platform, raw_devices_supported=True, elevated=True)
        app = RecoverpyApp(build_controller(), advice=advice)
        message = app._open_error_message(error)
        assert message.startswith(error.user_message)
        assert (MACOS_PRIVACY_HINT in message) is hinted
        app.controller.shutdown()


@pytest.mark.asyncio
async def test_technical_devices_are_listed_only_on_demand():
    from dataclasses import replace

    from recoverpy.lib.application.controller import Controller
    from recoverpy.lib.export.service import ExportService
    from recoverpy.lib.platforms.image import ImageBackend
    from recoverpy.lib.platforms.posix import PosixDestination
    from recoverpy.lib.storage.models import DiscoveryReport, SourceKind
    from recoverpy.lib.storage.service import StorageService
    from recoverpy.ui.widgets.source_list import SourceList

    class TwoDevices(ImageBackend):
        name = "devices"

        def discover(self, generation):
            disk = replace(
                self.describe("/dev/sda", generation), backend=self.name,
                kind=SourceKind.PHYSICAL_DISK, label="sda", source_id=f"d-{generation}-1",
            )
            loop = replace(disk, label="loop0", source_id=f"d-{generation}-2", technical=True)
            return DiscoveryReport(generation, (disk, loop))

    controller = Controller(
        StorageService({"devices": TwoDevices()}), export=ExportService(PosixDestination())
    )
    app = RecoverpyApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        listed = app.screen.query_one(SourceList)
        await _until(pilot, lambda: len(listed.sources) == 1)
        assert [source.label for source in listed.sources] == ["sda"]
        card = app.screen.query_one("#partitions-card")
        await _until(pilot, lambda: "1 technical hidden" in str(card.border_subtitle))
        await pilot.press("ctrl+t")
        await _until(pilot, lambda: len(listed.sources) == 2)
        assert "hidden" not in str(card.border_subtitle)
        await pilot.press("ctrl+t")
        await _until(pilot, lambda: len(listed.sources) == 1)
