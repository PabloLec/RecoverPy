"""What keeps the animations smooth: nothing is drawn or laid out for nothing."""

from __future__ import annotations

import pytest
from textual.widgets import Footer
from textual.widgets._footer import FooterKey

from recoverpy.lib.search.models import MAX_PAGE_SIZE
from recoverpy.ui.screens.modal import HelpModal
from recoverpy.ui.screens.screen_search import SearchScreen
from recoverpy.ui.widgets.actions import Keys
from recoverpy.ui.widgets.dots import DotCount
from recoverpy.ui.widgets.search_result_list import SearchResultList
from recoverpy.ui.widgets.search_status_pulse import SearchStatusPulse
from tests.ui.support import (
    BLOCK,
    in_place,
    make_app,
    make_image,
    start_search,
    until,
)


@pytest.mark.asyncio
async def test_only_the_screens_that_can_be_seen_are_drawn(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        screen = await start_search(pilot)
        assert app._background_screens == []
        await pilot.press("f1")
        await until(pilot, lambda: isinstance(app.screen, HelpModal))
        assert app._background_screens == [screen]


@pytest.mark.asyncio
async def test_the_spinner_does_not_lay_the_screen_out(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        screen = await start_search(pilot)
        pulse = screen.query_one(SearchStatusPulse)
        before = pulse._layout_updates
        pulse._next_frame()
        assert pulse._layout_updates == before


@pytest.mark.asyncio
async def test_the_search_starts_once_its_screen_is_in_place(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        started_when_settled = []
        start = app.controller.start_search

        def start_search_seen(*args, **kwargs):
            assert isinstance(app.screen, SearchScreen)
            started_when_settled.append(app.screen.settled)
            return start(*args, **kwargs)

        app.controller.start_search = start_search_seen
        await start_search(pilot)
        assert started_when_settled == [True]


@pytest.mark.asyncio
async def test_a_screen_is_shown_whole_and_nothing_moves(tmp_path, monkeypatch):
    """Drawing the parts one by one flickers; moving them lays the screen out."""
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await in_place(pilot)
        shown = []
        display = app._display

        def watch(screen, renderable):
            if isinstance(screen, SearchScreen) and not app._batch_count:
                cards = list(screen.query(".card"))
                shown.append((len(cards), [bool(card.styles.offset) for card in cards]))
            display(screen, renderable)

        monkeypatch.setattr(app, "_display", watch)
        await start_search(pilot)
        await in_place(pilot)
        assert shown and all(count == 2 and not any(moved) for count, moved in shown)
        assert app._batch_count == 0


@pytest.mark.asyncio
async def test_leaving_a_screen_that_is_being_built_gives_the_images_back(tmp_path):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        screen = SearchScreen(name="search")
        await app.push_screen(screen)
        await app.pop_screen()
        await until(pilot, lambda: app._batch_count == 0)


@pytest.mark.asyncio
async def test_the_count_only_draws_another_number(tmp_path, monkeypatch):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        screen = await start_search(pilot)
        await in_place(pilot)
        count = screen.query_one(DotCount)
        await until(pilot, lambda: count.shown == count.value == 1)  # it has rolled
        drawn = []
        monkeypatch.setattr(count, "refresh", lambda *_, layout=False, **__: drawn.append(layout))
        for shown in (1.1, 1.4, 1.6, 2.2, 9.4, 9.7):
            count.shown = shown
        assert drawn == [False, False, True]  # 2, then 9, then 10 which is wider


@pytest.mark.asyncio
async def test_the_keys_are_built_again_only_when_they_change(tmp_path, monkeypatch):
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)) as pilot:
        screen = await start_search(pilot)
        await in_place(pilot)
        keys = screen.query_one(Keys)
        await until(pilot, lambda: any(key.action == "group" for key in keys.query(FooterKey)))
        # What asks for them to be built: the building comes later, and that of an
        # earlier change could still be on its way. A failure shows the keys.
        asked = []
        build = Footer.bindings_changed
        monkeypatch.setattr(
            Footer, "bindings_changed", lambda self, of: asked.append(self._to_show()) or build(self, of)
        )
        for _ in range(3):
            screen.refresh_bindings()
            await pilot.pause()
        assert asked == []
        await pilot.press("g")  # "Group copies" becomes "Ungroup copies"
        await until(pilot, lambda: len(asked) == 1)


@pytest.mark.asyncio
async def test_a_page_of_results_is_built_in_several_steps(tmp_path, monkeypatch):
    image = tmp_path / "many.img"
    image.write_bytes(b"a\n" * (300 * BLOCK // 2))  # a result per block
    built = []
    extend = SearchResultList.extend

    def counted(self, items):
        items = list(items)
        built.append(len(items))
        return extend(self, items)

    monkeypatch.setattr(SearchResultList, "extend", counted)
    app = make_app(image)
    async with app.run_test(size=(120, 40)) as pilot:
        screen = await start_search(pilot, "a")
        await until(pilot, lambda: len(screen._result_list.hits) == MAX_PAGE_SIZE)
    assert max(built) <= 40 and sum(built) == MAX_PAGE_SIZE
