"""What keeps the animations smooth: nothing is drawn or laid out for nothing."""

from __future__ import annotations

import pytest

from recoverpy.ui.screens.modal import HelpModal
from recoverpy.ui.screens.screen_search import SearchScreen
from recoverpy.ui.widgets.search_status_pulse import SearchStatusPulse
from tests.ui.support import make_app, make_image, start_search, until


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
