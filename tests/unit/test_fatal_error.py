"""Fatal error boundary (V8-A15): no traceback with locals is printed."""

import subprocess
import sys
import textwrap

import pytest

from recoverpy.bootstrap import build_controller
from recoverpy.ui.app import FATAL_ERROR_MESSAGE, RecoverpyApp

MARKER = "RCPY_SYNTHETIC_SECRET_42"


class _CrashingApp(RecoverpyApp):
    def on_mount(self) -> None:
        secret = MARKER  # noqa: F841 - must never be rendered as a local
        raise RuntimeError("crash " + MARKER)


def test_unexpected_error_exits_non_zero_without_leaking_locals(tmp_path):
    script = textwrap.dedent(
        f"""
        from recoverpy.bootstrap import build_controller
        from recoverpy.ui.app import RecoverpyApp
        class App(RecoverpyApp):
            def on_mount(self):
                secret = {MARKER!r}
                raise RuntimeError("crash " + secret)
        app = App(build_controller())
        app.run(headless=True)
        raise SystemExit(app.return_code)
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True, text=True, cwd=tmp_path, timeout=60, check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert MARKER not in output
    assert FATAL_ERROR_MESSAGE.split(".")[0] in output


@pytest.mark.asyncio
async def test_pilot_still_reraises_the_original_failure():
    with pytest.raises(RuntimeError, match=MARKER):
        async with _CrashingApp(build_controller()).run_test() as pilot:
            await pilot.pause()
