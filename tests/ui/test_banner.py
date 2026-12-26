"""The logo keeps its pace when the application is busy."""

from __future__ import annotations

import pytest

from recoverpy.ui.widgets import banner
from recoverpy.ui.widgets.banner import Banner
from tests.ui.support import make_app, make_image


@pytest.mark.asyncio
async def test_the_logo_follows_the_clock_not_the_number_of_redraws(tmp_path, monkeypatch):
    now = 100.0
    monkeypatch.setattr(banner, "monotonic", lambda: now)
    app = make_app(make_image(tmp_path))
    async with app.run_test(size=(120, 40)):
        logo = app.screen.query_one(Banner)
        logo.pause_animation()  # advanced by hand below
        start = logo._frame
        now += banner._START_DELAY / 2
        logo._advance()
        assert logo._frame == start  # still building the screen
        now += banner._START_DELAY
        logo._advance()
        late = logo._frame
        now += 0.08  # two redraws were missed
        logo._advance()
        assert logo._frame - late == pytest.approx(0.08 * banner._FPS)
        late = logo._frame
        now += 5.0  # a stall: the grains do not jump
        logo._advance()
        assert logo._frame - late == pytest.approx(banner._LONGEST_STEP * banner._FPS)
