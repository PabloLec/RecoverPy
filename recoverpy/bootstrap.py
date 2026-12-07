"""Composition root: the only module that selects a platform and wires the app.

Nothing here runs at import time. `launch` is called by the CLI after argument
parsing; it checks the terminal before any discovery or source access, then
builds the components and runs the Textual application.
"""

from __future__ import annotations

import sys

from recoverpy.lib.application.models import EnvironmentAdvice
from recoverpy.log.logger import configure, log

TERMINAL_UNAVAILABLE_EXIT_CODE = 2


def environment_advice(platform: str | None = None) -> EnvironmentAdvice:
    """Collect informative environment facts for `platform` (default: current).

    Platform modules are imported lazily so a platform never loads another
    platform's native code. An unknown platform gets no raw device support and
    an unknown privilege state, never a Linux fallback.
    """
    platform = sys.platform if platform is None else platform
    if platform.startswith("linux"):
        from recoverpy.lib.platforms.linux import environment as linux_environment

        return EnvironmentAdvice(
            platform="linux",
            raw_devices_supported=True,
            elevated=linux_environment.is_elevated(),
        )
    if platform == "darwin":
        from recoverpy.lib.platforms.darwin import environment as darwin_environment

        # Raw device support on macOS arrives with its native adapter (R08).
        return EnvironmentAdvice(
            platform="darwin",
            raw_devices_supported=False,
            elevated=darwin_environment.is_elevated(),
        )
    # Windows token elevation is read by its native adapter (R07). Until then
    # the privilege state is honestly unknown.
    return EnvironmentAdvice(
        platform=platform, raw_devices_supported=False, elevated=None
    )


def launch(*, debug: bool) -> int:
    """Run the interactive application; return the process exit code."""
    configure(debug)

    from recoverpy.lib.platforms import terminal

    if not terminal.driver_streams_are_terminals(
        sys.platform, sys.__stdin__, sys.__stdout__, sys.__stderr__
    ):
        if sys.__stderr__ is not None:
            print(terminal.NOT_A_TERMINAL_MESSAGE, file=sys.__stderr__)
        return TERMINAL_UNAVAILABLE_EXIT_CODE

    advice = environment_advice()
    log.info(
        "bootstrap - platform=%s raw=%s elevated=%s",
        advice.platform,
        advice.raw_devices_supported,
        advice.elevated,
    )

    from recoverpy.ui.app import RecoverpyApp

    app = RecoverpyApp(advice=advice)
    app.run()
    return app.return_code if app.return_code is not None else 0
