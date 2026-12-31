"""The results, their filter, the blocks around them and read errors."""

from __future__ import annotations

import errno
import os
from dataclasses import replace

import pytest

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.application.models import SourcePhase
from recoverpy.lib.export.service import ExportService
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.platforms.posix import PosixDestination
from recoverpy.lib.search.models import ScanState
from recoverpy.lib.storage.service import StorageService
from recoverpy.ui.app import RecoverpyApp
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.screens.screen_result import ResultScreen
from recoverpy.ui.screens.screen_save import SaveScreen
from recoverpy.ui.screens.screen_search import SearchScreen
from recoverpy.ui.widgets.disk_map import DiskMap
from recoverpy.ui.widgets.rounded import Card
from tests.ui.support import (
    BLOCK,
    choose_folder,
    in_place,
    make_app,
    make_image,
    open_first_result,
    start_search,
    until,
)


class _BadSectorTransport:
    """A real file transport whose reads touching [bad, bad + 512) fail with EIO."""

    def __init__(self, inner, bad):
        self._inner, self._bad = inner, bad

    def read_native(self, offset, length):
        if offset < self._bad + 512 and self._bad < offset + length:
            raise OSError(errno.EIO, "Input/output error")
        return self._inner.read_native(offset, length)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _BadSectorImages(ImageBackend):
    def __init__(self, bad):
        super().__init__()
        self._bad = bad

    def open(self, descriptor):
        opened = super().open(descriptor)
        return replace(opened, transport=_BadSectorTransport(opened.transport, self._bad))


@pytest.mark.asyncio
async def test_result_shows_offsets_and_a_block_can_be_removed(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await start_search(pilot)
        result = await open_first_result(pilot)
        card = result.query_one("#block-card", Card)
        assert card.note == f"offset {3 * BLOCK:,} (0x{3 * BLOCK:x})"
        found = [segment.text for line in result._content.lines for segment in line
                 if segment.style is not None and segment.style.bold]
        assert found == ["Lorem ipsum"]  # the searched text stands out
        await pilot.press("a")
        await until(pilot, lambda: app.controller.selection.summary().count == 1)
        await until(pilot, lambda: result.check_action("unselect_block", ()) is True)
        assert result.check_action("select_block", ()) is False  # one action per key
        await pilot.press("a")
        await until(pilot, lambda: app.controller.selection.summary().count == 0)


@pytest.mark.asyncio
async def test_a_whole_file_is_selected_with_one_key_and_saved(tmp_path):
    text = b"".join(b"setting_%03d = value\n" % n for n in range(90))  # 4 blocks
    image = tmp_path / "disk.img"
    image.write_bytes(bytes(BLOCK * 3) + text.ljust(BLOCK * 6, b"\0"))
    out = tmp_path / "out"
    out.mkdir()
    app = make_app(image)
    async with app.run_test(size=(120, 40)) as pilot:
        await start_search(pilot, "setting_050")
        result = await open_first_result(pilot)
        await pilot.press("f")
        await until(pilot, lambda: result.check_action("unselect_file", ()) is True)
        assert result.check_action("select_file", ()) is False  # one action per key
        assert result.query_one("#block-card", Card).note.startswith("4 selected")
        await pilot.press("f")
        await until(pilot, lambda: result._selected_count == 0)
        await pilot.press("f")
        await until(pilot, lambda: result._selected_count == 4)
        await pilot.press("s")
        await until(pilot, lambda: isinstance(app.screen, SaveScreen))
        await choose_folder(pilot, out)
        await pilot.press("s")
        await until(pilot, lambda: app.screen.name == "save-modal")
    (saved,) = out.iterdir()
    assert saved.read_bytes() == text


@pytest.mark.asyncio
async def test_results_are_filtered_and_copies_counted_once(tmp_path):
    lines = [b"key = first", b"key = other", b"key = first", b"key = first"]
    image = tmp_path / "disk.img"
    image.write_bytes(b"".join(line.ljust(BLOCK, b"\0") for line in lines))
    app = make_app(image)
    async with app.run_test(size=(120, 40)) as pilot:
        screen = await start_search(pilot, "key")
        card = screen.query_one("#results-card", Card)

        def blocks() -> list[int]:
            return [hit.block_index for hit in screen._result_list.hits]

        await until(pilot, lambda: blocks() == [0, 1, 2, 3])
        await pilot.press("g")
        await until(pilot, lambda: blocks() == [0, 1])
        assert card.note == "2 of 4"
        copies = [str(label.content) for label in screen.query(".search-copies") if label.display]
        assert copies == ["  ×3"]
        await pilot.press("f", *"OTHER")
        await until(pilot, lambda: blocks() == [1])
        await pilot.press("x")  # typed in the field, not the key of an action
        await until(pilot, lambda: screen.query_one("#no-match").display)
        await pilot.press("backspace", "enter", "enter")
        await until(pilot, lambda: isinstance(app.screen, ResultScreen))
        assert app.screen._block_index == 1
        await pilot.press("b")
        await until(pilot, lambda: app.screen is screen)
        await pilot.press("f", "escape")  # clears the filter, stays on the screen
        await pilot.press("g")
        await until(pilot, lambda: blocks() == [0, 1, 2, 3])
        assert app.screen is screen and card.note == ""


@pytest.mark.asyncio
async def test_the_hidden_filter_never_has_the_focus(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        screen = SearchScreen(name="search")
        await app.push_screen(screen)  # its source is not open yet
        await pilot.pause()
        assert app.focused is not screen._filter
        await pilot.press("escape")
        await until(pilot, lambda: app.screen is not screen)


@pytest.mark.skipif(os.name == "nt", reason="POSIX destination in this test")
@pytest.mark.asyncio
async def test_a_read_error_can_be_skipped_after_explicit_confirmation(tmp_path):
    image = make_image(tmp_path, at_block=6)
    backend = _BadSectorImages(bad=1024)
    controller = Controller(
        StorageService({"image": backend}, image_backend=backend),
        export=ExportService(PosixDestination()),
    )
    app = RecoverpyApp(controller, initial_image=str(image))
    async with app.run_test(size=(120, 40)) as pilot:
        screen = await start_search(pilot)
        assert screen._run is not None and screen._run.state is ScanState.FAILED
        await until(pilot, lambda: screen.check_action("skip_unreadable", ()))
        await pilot.press("u")
        await until(pilot, lambda: isinstance(app.screen, ConfirmModal))
        await pilot.click("#confirm-button")
        await until(
            pilot,
            lambda: screen._run is not None and screen._run.state is ScanState.COMPLETED_WITH_GAPS,
        )
        assert screen._run.counters.admitted == 1
        assert not screen.check_action("skip_unreadable", ())
        await until(pilot, lambda: "512 bytes could not be read, in 1 place"
                    in str(screen._scan_card._notice.render()))


@pytest.mark.asyncio
async def test_a_multi_line_query_is_not_offered_to_skip_read_errors(tmp_path):
    image = make_image(tmp_path)
    backend = _BadSectorImages(bad=0)
    controller = Controller(StorageService({"image": backend}, image_backend=backend))
    app = RecoverpyApp(controller, initial_image=str(image))
    async with app.run_test(size=(120, 40)) as pilot:
        screen = await start_search(pilot, "Lorem\nipsum")
        assert screen._run is not None and screen._run.state is ScanState.FAILED
        await pilot.pause()
        assert not screen.check_action("skip_unreadable", ())
        assert not controller.can_skip_unreadable()


@pytest.mark.asyncio
async def test_ignoring_case_finds_and_highlights_the_other_spelling(tmp_path):
    app = make_app(make_image(tmp_path, "Un CAFÉ noir".encode()))
    async with app.run_test(size=(120, 40)) as pilot:
        screen = await start_search(pilot, "café")
        assert screen.query_one("#no-match").display  # as typed, unless asked
        await pilot.press("b")
        await until(pilot, lambda: app.controller.poll().phase is SourcePhase.EMPTY)
        await in_place(pilot)
        assert await pilot.click("#ignore-case")
        await start_search(pilot, "café")
        assert app.trail[-1] == "café (any case)"
        result = await open_first_result(pilot)
        found = [segment.text for line in result._content.lines for segment in line
                 if segment.style is not None and segment.style.bold]
        assert found == ["CAFÉ"]
        assert not result._changed.display


def test_the_disk_map_places_what_matters():
    disk_map = DiskMap()
    disk_map.show(read=50, size=100, found=[25], unreadable=[(0, 10)])
    assert disk_map.cells(10) == ["unreadable", "read", "found", *["read"] * 2, *["unread"] * 5]
    disk_map.show(read=100, size=100, found=[], unreadable=[(0, 10)])
    assert disk_map.cells(10)[2:] == ["found", *["read"] * 7]


@pytest.mark.asyncio
async def test_navigation_keys_move_the_choice_and_not_only_the_view(tmp_path):
    image = tmp_path / "many.img"
    image.write_bytes(b"".join(b"line %04d".ljust(512, b".") % i for i in range(60)))
    app = make_app(image)
    async with app.run_test(size=(120, 40)) as pilot:
        screen = await start_search(pilot, "line")
        results = screen._result_list
        await until(pilot, lambda: len(results.hits) == 60)
        await pilot.press("end")
        assert results.index == 59
        await pilot.press("pageup")
        assert 0 < results.index < 59
        await pilot.press("home")
        assert results.index == 0
        await pilot.press("pagedown")
        assert 0 < results.index < 59
        await pilot.press("end", "enter")
        await until(pilot, lambda: isinstance(app.screen, ResultScreen))
        assert app.screen._block_index == 59
