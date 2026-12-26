"""UI checklist of the reference (§20.4, §20.7): keys, paste, literal labels,
terminal sizes, selection edits, save retry, destination picker, quit while
scanning. Real temporary images, real controller, no mock of the engine."""

from __future__ import annotations

import errno
import os
from dataclasses import replace
from pathlib import Path

import pytest
from textual import events
from textual.widgets import Button, DirectoryTree, Input, Label, Select, TextArea
from textual.widgets._footer import FooterKey

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.application.models import SourcePhase
from recoverpy.lib.export.models import SaveKind
from recoverpy.lib.export.service import ExportService
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.platforms.posix import PosixDestination
from recoverpy.lib.search.models import Encoding, ScanState
from recoverpy.lib.storage.models import DiscoveryReport, MountState, SourceKind
from recoverpy.lib.storage.service import StorageService
from recoverpy.ui.app import RecoverpyApp
from recoverpy.ui.screens.modal import ConfirmModal
from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.screens.screen_result import ResultScreen
from recoverpy.ui.screens.screen_save import SaveScreen
from recoverpy.ui.screens.screen_search import SearchScreen
from recoverpy.ui.widgets.actions import ActionButton
from recoverpy.ui.widgets.disk_map import DiskMap
from recoverpy.ui.widgets.rounded import Card, _corner
from recoverpy.ui.widgets.source_list import ChoiceMark, SourceList
from recoverpy.ui.widgets.top_bar import TopBar
from tests.ui.support import (
    BLOCK,
    NEEDLE,
    add_shown_block,
    choose_folder,
    in_place,
    make_app,
    make_image,
    open_first_result,
    start_search,
    until,
)


def _start_button(app: RecoverpyApp) -> Button:
    return app.screen.query_one("#start-search-button", Button)


@pytest.mark.asyncio
async def test_pasted_lines_are_all_kept_and_question_mark_stays_typable(tmp_path):
    # V8-A13: a single-line Input kept only "alpha". Paste goes through the App.
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        query = app.screen.query_one("#search-input", TextArea)
        query.focus()
        app.post_message(events.Paste("alpha\nbeta\r\ngamma"))
        await until(pilot, lambda: "gamma" in query.text)
        assert query.text.splitlines() == ["alpha", "beta", "gamma"]
        await pilot.press("question_mark")
        await pilot.pause()
        assert query.text.endswith("?")
        assert app.screen.name == "params"  # no help modal stole the key


@pytest.mark.asyncio
async def test_start_needs_both_a_query_and_a_source(tmp_path):
    app = make_app()
    async with app.run_test(size=(120, 40)) as pilot:
        query = app.screen.query_one("#search-input", TextArea)
        image = app.screen.query_one("#image-path-input", Input)
        assert _start_button(app).disabled
        query.load_text("   \n  ")
        await pilot.pause()
        image.value = str(make_image(tmp_path))
        await pilot.pause()
        assert _start_button(app).disabled  # whitespace is not a query
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert app.screen.name == "params"
        query.load_text("Lorem")
        await pilot.pause()
        assert not _start_button(app).disabled
        image.value = ""
        await pilot.pause()
        assert _start_button(app).disabled


@pytest.mark.asyncio
async def test_tab_and_shift_tab_move_the_focus(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        query = app.screen.query_one("#search-input", TextArea)
        assert app.focused is query
        # The focus chain changes when the screen shows the discovered
        # devices: wait for the screen, not only for the controller.
        await until(pilot, lambda: app.controller.poll().discovery is not None)
        report = app.controller.poll().discovery
        assert report is not None
        screen = app.screen
        await until(pilot, lambda: screen._discovered == report.sources
                    and screen._source_list.sources == screen._visible_sources())
        await pilot.pause()
        await pilot.press("tab")
        assert app.focused is not query
        await pilot.press("shift+tab")
        assert app.focused is query


@pytest.mark.parametrize("size", [(40, 12), (80, 24)])
@pytest.mark.asyncio
async def test_small_terminals_keep_the_whole_route_usable(tmp_path, size):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=size) as pilot:
        search = await start_search(pilot)
        assert search._run.counters.admitted == 1
        result = await open_first_result(pilot)
        await pilot.press("a")
        await until(pilot, lambda: app.controller.selection.summary().count == 1)
        assert result._block_index == 3
        await pilot.resize_terminal(120, 40)
        await pilot.resize_terminal(*size)
        await pilot.press("b")
        await until(pilot, lambda: isinstance(app.screen, SearchScreen))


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
async def test_device_names_get_opaque_ids_and_are_rendered_literally():
    # V8-A6/A7: "dm-0" and "dm0" collided, digits and accents broke the ids,
    # markup in a mount point was interpreted, escapes reached the screen.
    labels = [
        ("dm-0", None),
        ("dm0", None),
        ("1disk", None),
        ("é", None),
        ("same", None),
        ("same", None),
        ("[bold]x[/]", "/mnt/[/]\x1b[2J"),
        ("evil\u202e", None),
    ]
    app = RecoverpyApp(_devices_controller(labels))
    async with app.run_test(size=(120, 40)) as pilot:
        listed = app.screen.query_one(SourceList)
        await until(pilot, lambda: len(listed.children) == len(labels))
        ids = [item.id for item in listed.children]
        assert len(set(ids)) == len(labels)
        assert all(item_id and item_id.isascii() for item_id in ids)
        await until(pilot, lambda: all(item.query(Label) for item in listed.children))
        rows = [str(row.render()) for row in listed.query(Label)]
        assert any("[bold]x[/]" in row for row in rows)
        assert any("/mnt/[/]\\x1b[2J" in row for row in rows)
        assert all("\x1b" not in row and "\u202e" not in row for row in rows)
        listed.index = 1
        await pilot.pause()
        assert app.screen.query_one(SourceList).selected().label == "dm0"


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
async def test_quit_during_a_scan_stops_it_and_waits_for_the_worker(tmp_path):
    image = tmp_path / "large.img"
    with image.open("wb") as handle:
        handle.truncate(4 << 30)  # sparse: the scan outlives the key press
    before = image.stat()
    app = make_app(image)
    app.animation_level = "none"  # a key press waits for the end of the animations
    async with app.run_test(size=(120, 40)) as pilot:
        app.screen.query_one("#search-input", TextArea).load_text("needle")
        await pilot.pause()
        await pilot.press("ctrl+s")
        await until(pilot, lambda: isinstance(app.screen, SearchScreen))
        screen = app.screen
        await until(pilot, lambda: screen._run is not None)
        assert not screen._run.state.terminal
        await pilot.press("ctrl+q")
        await until(pilot, lambda: app.controller.idle, timeout=30)
    assert app.return_code in (None, 0)
    after = image.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)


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
async def test_a_utf16_search_shows_its_results_as_text(tmp_path):
    image = make_image(tmp_path, payload="Lorem ipsum été".encode("utf-16-le"))
    app = make_app(image)
    async with app.run_test(size=(120, 40)) as pilot:
        app.screen.query_one("#encoding-select", Select).value = Encoding.UTF16LE
        screen = await start_search(pilot, "ipsum")
        assert screen._run is not None and screen._run.state is ScanState.COMPLETED
        await until(pilot, lambda: len(screen._result_list.hits) == 1)
        row = screen._result_list._rows[0]
        assert "Lorem ipsum été" in row.line
        assert "UTF-16 LE" in str(screen.query_one(TopBar).render())
        result = await open_first_result(pilot)
        # The block view wraps lines: compare the text without the breaks.
        await until(pilot, lambda: "Lorem ipsum été" in "".join(
            line.text for line in result._content.lines
        ))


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


@pytest.mark.asyncio
async def test_the_tests_cannot_reach_the_devices_of_the_machine():
    app = make_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: app.controller.poll().discovery is not None)
        assert app.controller.poll().discovery.sources == ()


@pytest.mark.asyncio
async def test_hexadecimal_bytes_have_no_case(tmp_path):
    app = make_app(make_image(tmp_path, b"abc"))
    async with app.run_test(size=(120, 40)) as pilot:
        await in_place(pilot)
        assert await pilot.click("#ignore-case")
        app.screen.query_one("#encoding-select", Select).value = Encoding.HEX
        await pilot.pause()
        ignore_case = app.screen.query_one("#ignore-case")
        assert ignore_case.disabled and ignore_case.value
        screen = await start_search(pilot, "41 42 43")
        assert screen.query_one("#no-match").display


@pytest.mark.asyncio
async def test_an_invalid_hex_query_is_explained_and_not_started(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        app.screen.query_one("#encoding-select", Select).value = Encoding.HEX
        app.screen.query_one("#search-input", TextArea).load_text("4c 6f 7")
        await pilot.pause()
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert not isinstance(app.screen, SearchScreen)
        assert app.controller.poll().run is None


@pytest.mark.asyncio
async def test_enter_searches_and_shift_enter_adds_a_line(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        query = app.screen.query_one("#search-input", TextArea)
        await pilot.press(*"Lorem", "shift+enter", *"ipsum")
        assert query.text == "Lorem\nipsum"
        query.load_text("Lorem")
        await pilot.pause()
        await pilot.press("enter")
        await until(pilot, lambda: isinstance(app.screen, SearchScreen))
        assert query.text == "Lorem"


@pytest.mark.asyncio
async def test_choosing_a_device_replaces_the_disk_image():
    app = RecoverpyApp(_devices_controller([("sda", None), ("sdb", None)]), initial_image="a.img")
    async with app.run_test(size=(120, 40)) as pilot:
        listed = app.screen.query_one(SourceList)
        await until(pilot, lambda: len(listed.children) == 2)

        def chosen() -> list[bool]:
            return [mark.has_class("-chosen") for mark in app.screen.query(ChoiceMark)]

        await until(pilot, lambda: len(chosen()) == 3)  # the rows are built after the list
        assert chosen() == [False, False, True]  # the image, below the devices
        listed.focus()
        await pilot.press("down")
        await until(pilot, lambda: sum(chosen()[:2]) == 1)
        assert not chosen()[2]
        app.screen.query_one("#image-path-input", Input).focus()
        await until(pilot, lambda: chosen() == [False, False, True])
        await pilot.click("#source-1")
        await until(pilot, lambda: chosen() == [False, True, False])


@pytest.mark.asyncio
async def test_an_action_is_shown_once_as_a_button_or_in_the_footer(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await start_search(pilot)
        await open_first_result(pilot)

        def in_footer() -> bool:
            return "select_block" in {key.action for key in app.screen.query(FooterKey)}

        assert app.screen.query_one("#select-block-button").region.area > 0
        await until(pilot, lambda: not in_footer())
        await pilot.resize_terminal(60, 20)
        await until(pilot, in_footer)  # no room for buttons
        assert app.screen.query_one("#select-block-button").region.area == 0


def test_the_disk_map_places_what_matters():
    disk_map = DiskMap()
    disk_map.show(read=50, size=100, found=[25], unreadable=[(0, 10)])
    assert disk_map.cells(10) == ["unreadable", "read", "found", *["read"] * 2, *["unread"] * 5]
    disk_map.show(read=100, size=100, found=[], unreadable=[(0, 10)])
    assert disk_map.cells(10)[2:] == ["found", *["read"] * 7]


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


@pytest.mark.parametrize("size", [(20, 8), (10, 5)])
@pytest.mark.asyncio
async def test_a_tiny_terminal_does_not_crash(size):
    app = make_app()
    async with app.run_test(size=size) as pilot:
        await pilot.resize_terminal(120, 40)
        await pilot.resize_terminal(*size)
        assert app.screen.name == "params"


@pytest.mark.asyncio
async def test_leaving_a_screen_during_its_animations_is_safe(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        for _ in range(3):
            screen = PathPickerScreen("directory", str(tmp_path))
            app.push_screen(screen)
            await pilot.pause(0.05)
            screen.dismiss(None)
            await pilot.pause(0.3)
        assert app.screen.name == "params"


def test_corners_are_round_and_symmetrical():
    top = [_corner(column, 0, 3, 3, 0) for column in range(3)]
    covers = [corner.ink + corner.paper for corner in top]
    assert covers == sorted(covers)  # fuller away from the corner
    assert _corner(2, 1, 3, 3, 0).char in "█ "  # the middle line is whole there


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(200, 60), (120, 36), (100, 30), (80, 24)])
async def test_every_screen_keeps_the_same_edges_and_rhythm(tmp_path, size) -> None:
    """One centred column: the cards, the buttons and the keys share its edges."""
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=size) as pilot:

        def check_page() -> None:
            screen = app.screen
            frame = screen.query_one("#frame").region
            assert abs(frame.x - (size[0] - frame.right)) <= 1, "centred"
            page = screen.query_one("#page").content_region
            for widget in [*screen.query(".card"), *screen.query(ActionButton)]:
                if widget.display and widget.region.area:
                    assert page.contains_region(widget.region), f"{widget} is cut"
            primary = [b for b in screen.query(ActionButton) if b.variant == "primary" and b.display]
            assert len(primary) == 1, "one main action"
            first = primary[0].parent.query(ActionButton).first()
            assert first is primary[0] or first.region.right < primary[0].region.x, (
                "going back is on the left, the main action on the right"
            )

        await in_place(pilot)
        check_page()
        await start_search(pilot)
        await in_place(pilot)
        check_page()
        await open_first_result(pilot)
        await in_place(pilot)
        check_page()
        await add_shown_block(pilot)
        check_page()
        await pilot.press("s")
        await until(pilot, lambda: isinstance(app.screen, SaveScreen))
        await in_place(pilot)
        check_page()
        card = app.screen.query_one("#save-card").region
        assert abs(card.x - (size[0] - card.right)) <= 1
        await pilot.press("e")
        await until(pilot, lambda: isinstance(app.screen, PathPickerScreen))
        await in_place(pilot)
        check_page()


@pytest.mark.asyncio
async def test_clicking_an_action_leaves_the_focus_on_the_content(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await start_search(pilot)
        await open_first_result(pilot)
        content = app.screen.query_one("#block-content")
        assert app.focused is content
        await pilot.click("#select-block-button")
        await until(pilot, lambda: app.controller.selection.summary().count == 1)
        assert app.focused is content
