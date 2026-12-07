import sys

import pytest

from recoverpy.lib.application.models import EnvironmentAdvice
from recoverpy.ui.app import RecoverpyApp

v2_linux_only = pytest.mark.skipif(
    sys.platform != "linux", reason="v2 Linux-only behaviour, replaced by the v3 route in R05"
)


LINUX_ROOT = EnvironmentAdvice(platform="linux", raw_devices_supported=True, elevated=True)


@pytest.mark.asyncio
async def test_not_root():
    advice = EnvironmentAdvice(platform="linux", raw_devices_supported=True, elevated=False)
    async with RecoverpyApp(advice=advice).run_test() as p:
        await p.pause()

        assert p.app.screen.name == "root-error-modal"

        await p.click("#ok-button")
        await p.pause()

        assert p.app.screen.name == "params"


@pytest.mark.asyncio
async def test_unknown_privilege_shows_no_notice():
    advice = EnvironmentAdvice(platform="linux", raw_devices_supported=True, elevated=None)
    async with RecoverpyApp(advice=advice).run_test() as p:
        await p.pause()

        assert p.app.screen.name == "params"


@pytest.mark.asyncio
async def test_elevated_linux_shows_no_notice():
    async with RecoverpyApp(advice=LINUX_ROOT).run_test() as p:
        await p.pause()

        assert p.app.screen.name == "params"


@pytest.mark.asyncio
async def test_not_linux():
    advice = EnvironmentAdvice(platform="darwin", raw_devices_supported=False, elevated=True)
    async with RecoverpyApp(advice=advice).run_test() as p:
        await p.pause()

        assert p.app.screen.name == "linux-error-modal"

        await p.click("#ok-button")
        await p.pause()

        assert p.app.screen.name == "params"


@v2_linux_only
@pytest.mark.asyncio
async def test_multiple_errors():
    advice = EnvironmentAdvice(platform="darwin", raw_devices_supported=False, elevated=False)
    async with RecoverpyApp(advice=advice).run_test() as p:
        await p.pause()

        for _ in range(2):
            assert "error" in p.app.screen.name
            await p.click("#ok-button")
            await p.pause()

        assert p.app.screen.name == "params"
