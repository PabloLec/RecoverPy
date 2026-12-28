"""The first screen: the text, the encodings, the devices and the paths."""

from __future__ import annotations

from dataclasses import replace

import pytest
from textual import events
from textual.widgets import Button, Input, Label, Select, TextArea

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.export.service import ExportService
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.platforms.posix import PosixDestination
from recoverpy.lib.search.models import Encoding, ScanState
from recoverpy.lib.storage.models import DiscoveryReport, MountState, SourceKind
from recoverpy.lib.storage.service import StorageService
from recoverpy.ui.app import RecoverpyApp
from recoverpy.ui.screens.screen_search import SearchScreen
from recoverpy.ui.widgets.path_input import dropped_path
from recoverpy.ui.widgets.source_list import ChoiceMark, SourceList
from recoverpy.ui.widgets.top_bar import TopBar
from tests.ui.support import (
    in_place,
    make_app,
    make_image,
    open_first_result,
    start_search,
    until,
)


def _start_button(app: RecoverpyApp) -> Button:
    return app.screen.query_one("#start-search-button", Button)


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
async def test_pasted_lines_are_all_kept_and_question_mark_stays_typable(tmp_path):
    # A single-line Input kept only "alpha". Paste goes through the App.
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
async def test_device_names_get_opaque_ids_and_are_rendered_literally():
    # "dm-0" and "dm0" collided, digits and accents broke the ids,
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


@pytest.mark.parametrize(
    ("pasted", "path"),
    [
        ("/data/disk.img", "/data/disk.img"),
        ("'/data/my disk.img' ", "/data/my disk.img"),
        ("'/data/it'\\''s.img'", "/data/it's.img"),
        ("/data/my\\ disk.img", "/data/my disk.img"),
        ('"C:\\my disks\\a.img"', "C:\\my disks\\a.img"),
        ("C:\\disks\\a.img", "C:\\disks\\a.img"),
        ("file:///data/my%20disk.img", "/data/my disk.img"),
        ("file:///C:/disks/a.img", "C:/disks/a.img"),
        ("/data/my disk.img", "/data/my disk.img"),
        ("'not closed", "'not closed"),
        ("\n", ""),
    ],
)
def test_a_path_is_read_as_terminals_paste_a_dropped_file(pasted, path):
    assert dropped_path(pasted) == path


@pytest.mark.asyncio
async def test_a_file_dropped_on_the_path_field_is_searched(tmp_path):
    image = make_image(tmp_path)
    app = make_app()
    async with app.run_test(size=(120, 40)) as pilot:
        field = app.screen.query_one("#image-path-input", Input)
        field.focus()
        app.post_message(events.Paste(f"'{image}'"))
        await until(pilot, lambda: field.value != "")
        assert field.value == str(image)
        await start_search(pilot)


@pytest.mark.asyncio
async def test_a_device_can_be_given_by_its_path():
    app = RecoverpyApp(_devices_controller([("sda", None)]))
    asked = []
    async with app.run_test(size=(120, 40)) as pilot:
        screen = app.screen
        await until(pilot, lambda: screen._discovered != ())
        # As the system writes it: Windows adds a drive.
        screen.query_one("#image-path-input", Input).value = screen._discovered[0].locator
        app.controller.open_source = lambda descriptor: bool(asked.append(descriptor.label))
        screen.query_one("#search-input", TextArea).load_text("text")
        await pilot.pause()
        await pilot.press("ctrl+s")
        await until(pilot, lambda: asked != [])
    assert asked == ["sda"]


@pytest.mark.asyncio
async def test_the_last_device_is_chosen_with_one_key():
    app = RecoverpyApp(_devices_controller([(f"sd{letter}", None) for letter in "abcdef"]))
    async with app.run_test(size=(120, 40)) as pilot:
        await until(pilot, lambda: len(app.screen.query_one(SourceList).sources) == 6)
        devices = app.screen.query_one(SourceList)
        devices.focus()
        await pilot.press("end")
        await until(pilot, lambda: devices.query(ChoiceMark).last().has_class("-chosen"))
        assert devices.selected().label == "sdf"
