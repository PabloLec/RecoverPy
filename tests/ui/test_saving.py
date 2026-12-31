"""What is saved, where, and what happens to the selection."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from textual.widgets import DirectoryTree, Input, Select

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.application.models import SourcePhase
from recoverpy.lib.export.models import SaveKind
from recoverpy.lib.export.service import ExportService
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.platforms.posix import PosixDestination
from recoverpy.lib.storage.models import DiscoveryReport, MountState, SourceKind
from recoverpy.lib.storage.service import StorageService
from recoverpy.ui.app import RecoverpyApp
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.screens.screen_save import SaveScreen
from recoverpy.ui.screens.screen_search import SearchScreen
from tests.ui.support import (
    BLOCK,
    NEEDLE,
    add_shown_block,
    choose_folder,
    make_app,
    make_image,
    open_first_result,
    start_search,
    until,
)


def _devices_controller(labels: list[tuple[str, str | None]]) -> Controller:
    """Discovery returning devices with untrusted names and mount points."""

    class Devices(ImageBackend):
        name = "devices"

        def discover(self, generation):
            base = self.describe("/dev/null", generation)
            sources = tuple(
                replace(
                    base,
                    backend=self.name,
                    kind=SourceKind.PARTITION,
                    label=label,
                    source_id=f"d-{generation}-{index}",
                    mount_state=MountState.MOUNTED if mount else MountState.UNMOUNTED,
                    mount_points=(mount,) if mount else (),
                )
                for index, (label, mount) in enumerate(labels)
            )
            return DiscoveryReport(generation, sources)

    return Controller(
        StorageService({"devices": Devices()}), export=ExportService(PosixDestination())
    )


@pytest.mark.asyncio
async def test_a_block_of_nul_bytes_can_be_added_and_saved_exactly(tmp_path):
    image = make_image(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    app = make_app(image)
    async with app.run_test(size=(120, 40)) as pilot:
        await start_search(pilot)
        result = await open_first_result(pilot)
        await pilot.press("left")
        await until(pilot, lambda: result._preview is not None and result._block_index == 2)
        assert result.check_action("select_block", ()) is True
        await add_shown_block(pilot)
        await pilot.press("s")
        await until(pilot, lambda: isinstance(app.screen, SaveScreen))
        await choose_folder(pilot, out)
        await pilot.click("#format-binary")
        await pilot.press("s")
        await until(pilot, lambda: app.screen.name == "save-modal")
    (saved,) = out.iterdir()
    assert saved.read_bytes() == b"\x00" * BLOCK


@pytest.mark.asyncio
async def test_a_new_search_can_discard_the_unsaved_selection_after_confirming(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await start_search(pilot)
        await open_first_result(pilot)
        await pilot.press("a")
        await until(pilot, lambda: app.controller.selection.summary().count == 1)
        first = app.controller.selection.blocks()[0].session_id
        await pilot.press("b")
        await until(pilot, lambda: isinstance(app.screen, SearchScreen))
        await pilot.press("b")
        await until(pilot, lambda: app.controller.poll().phase is SourcePhase.EMPTY)
        await start_search(pilot)
        await open_first_result(pilot)
        await pilot.press("a")
        await until(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.press("escape")
        await pilot.pause()
        assert app.controller.selection.blocks()[0].session_id == first  # kept
        await pilot.press("a")
        await until(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.click("#confirm-button")
        await until(
            pilot, lambda: app.controller.selection.blocks()[0].session_id != first
        )
        assert app.controller.selection.summary().count == 1


@pytest.mark.asyncio
async def test_a_failed_save_keeps_the_selection_and_can_be_retried(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await start_search(pilot)
        await open_first_result(pilot)
        await add_shown_block(pilot)
        await pilot.press("s")
        await until(pilot, lambda: isinstance(app.screen, SaveScreen))
        await choose_folder(pilot, tmp_path / "missing")
        await pilot.press("s")
        await until(pilot, lambda: app.screen.name == "save-error-modal")
        outcome = app.controller.poll().save_outcome
        assert outcome is not None and outcome.kind is SaveKind.NOT_CREATED
        assert app.controller.selection.summary().count == 1
        await pilot.click("#ok-button")
        await until(pilot, lambda: isinstance(app.screen, SaveScreen))
        await choose_folder(pilot, out)
        await pilot.press("s")
        await until(pilot, lambda: app.screen.name == "save-modal")
    assert NEEDLE in next(out.iterdir()).read_bytes()


@pytest.mark.asyncio
async def test_destination_picker_reaches_any_folder_typed_or_above_home(tmp_path):
    usb = tmp_path / "media" / "usb stick é"
    usb.mkdir(parents=True)
    app = make_app()
    async with app.run_test(size=(120, 40)) as pilot:
        picked: list[str | None] = []
        await app.push_screen(PathPickerScreen("directory", str(tmp_path)), picked.append)
        picker = app.screen
        field = picker.query_one("#path-input", Input)
        field.value = str(usb)
        await picker.query_one("#path-input", Input).action_submit()
        await until(pilot, lambda: str(picker.query_one(DirectoryTree).path) == str(usb))
        picker.query_one(DirectoryTree).focus()
        await pilot.press("backspace")
        await until(pilot, lambda: Path(picker.query_one(DirectoryTree).path) == usb.parent)
        await pilot.click("#confirm-button")
        await until(pilot, lambda: picked != [])
    assert picked == [str(usb.parent)]


@pytest.mark.asyncio
async def test_picker_goes_to_a_place_given_by_the_application(tmp_path):
    usb = tmp_path / "usb"
    usb.mkdir()
    app = RecoverpyApp(_devices_controller(["disk"]), places=lambda: [str(usb)])
    async with app.run_test(size=(120, 40)) as pilot:
        await app.push_screen(PathPickerScreen("directory", str(tmp_path)))
        picker = app.screen
        places = picker.query_one("#path-places", Select)
        await until(pilot, lambda: len(places._options) == 2)  # the prompt and the place
        places.value = str(usb)
        await until(pilot, lambda: str(picker.query_one(DirectoryTree).path) == str(usb))


@pytest.mark.asyncio
async def test_picker_checks_a_folder_typed_without_enter(tmp_path):
    app = make_app()
    async with app.run_test(size=(120, 40)) as pilot:
        picked: list[str | None] = []
        (tmp_path / "usb").mkdir()
        await app.push_screen(PathPickerScreen("directory", str(tmp_path)), picked.append)
        field = app.screen.query_one("#path-input", Input)
        field.value = str(tmp_path / "missing")
        await pilot.click("#confirm-button")
        await pilot.pause(0.2)
        assert picked == []
        field.value = str(tmp_path / "usb")
        await pilot.click("#confirm-button")
        await until(pilot, lambda: picked != [])
    assert picked == [str(tmp_path / "usb")]
