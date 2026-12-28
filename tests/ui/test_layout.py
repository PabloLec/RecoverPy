"""Sizes of terminal, focus, corners and what stays usable meanwhile."""

from __future__ import annotations

import pytest
from textual.widgets import TextArea
from textual.widgets._footer import FooterKey

from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.screens.screen_save import SaveScreen
from recoverpy.ui.screens.screen_search import SearchScreen
from recoverpy.ui.widgets.actions import ActionButton
from recoverpy.ui.widgets.rounded import _corner
from tests.ui.support import (
    add_shown_block,
    in_place,
    make_app,
    make_image,
    open_first_result,
    start_search,
    until,
)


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
