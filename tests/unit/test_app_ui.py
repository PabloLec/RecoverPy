import sys

import pytest
from textual.widgets import Footer

from recoverpy.ui.app import RecoverpyApp

v2_linux_only = pytest.mark.skipif(
    sys.platform != "linux", reason="v2 Linux-only behaviour, replaced by the v3 route in R05"
)



@pytest.mark.asyncio
async def test_app_displays_footer_with_bindings(mocker) -> None:

    async with RecoverpyApp().run_test() as pilot:
        await pilot.pause()
        assert isinstance(pilot.app.query_one(Footer), Footer)
        assert any(binding.key == "question_mark" for binding in pilot.app.BINDINGS)


@v2_linux_only
@pytest.mark.asyncio
async def test_question_mark_opens_keyboard_help_modal(mocker) -> None:

    async with RecoverpyApp().run_test() as pilot:
        await pilot.pause()
        await pilot.app.action_show_keyboard_help()
        await pilot.pause()

        assert pilot.app.screen.name == "keyboard-help-modal"
        await pilot.click("#ok-button")
        await pilot.pause()
        assert pilot.app.screen.name == "params"


@pytest.mark.asyncio
async def test_question_mark_is_idempotent_when_help_modal_is_open(mocker) -> None:

    async with RecoverpyApp().run_test() as pilot:
        await pilot.pause()
        await pilot.app.action_show_keyboard_help()
        await pilot.pause()
        assert pilot.app.screen.name == "keyboard-help-modal"

        await pilot.app.action_show_keyboard_help()
        await pilot.pause()
        assert pilot.app.screen.name == "keyboard-help-modal"
