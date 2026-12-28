"""Composition root: the only module that selects a platform and wires the app.

Nothing here runs at import time. `launch` is called by the CLI after argument
parsing; it checks the terminal before any discovery or source access, then
builds the components and runs the Textual application.
"""

from __future__ import annotations

import gc
import signal
import sys
from typing import TYPE_CHECKING

from recoverpy.lib.application.models import EnvironmentAdvice
from recoverpy.log.logger import configure, log

if TYPE_CHECKING:
    from recoverpy.lib.application.controller import Controller
    from recoverpy.lib.export.contracts import Destination
    from recoverpy.lib.storage.contracts import StorageBackend
    from recoverpy.ui.app import RecoverpyApp

TERMINAL_UNAVAILABLE_EXIT_CODE = 2
# The search thread waits this long for the interface to give way. Longer than
# Python's default, 5 ms: the images are drawn faster, and the search is as fast.
THREAD_SWITCH_SECONDS = 0.01
FULL_COLLECTION_EVERY = 100  # smaller ones; 10 by default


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

        return EnvironmentAdvice(
            platform="darwin",
            raw_devices_supported=True,
            elevated=darwin_environment.is_elevated(),
        )
    if platform == "win32":
        from recoverpy.lib.platforms.windows import environment as windows_environment

        return EnvironmentAdvice(
            platform="win32",
            raw_devices_supported=True,
            elevated=windows_environment.is_elevated(),
        )
    return EnvironmentAdvice(
        platform=platform, raw_devices_supported=False, elevated=None
    )


def build_controller(platform: str | None = None) -> Controller:
    """Wire storage, export and the controller for `platform` (default: current)."""
    from recoverpy.lib.application.controller import Controller
    from recoverpy.lib.export.service import ExportService
    from recoverpy.lib.platforms.image import ImageBackend
    from recoverpy.lib.storage.service import StorageService

    platform = sys.platform if platform is None else platform
    image = ImageBackend()
    backends: dict[str, StorageBackend] = {image.name: image}
    topology = None
    if platform.startswith("linux"):
        from recoverpy.lib.platforms.linux.device import LinuxBlockBackend
        from recoverpy.lib.platforms.linux.proof import LinuxStorageProof

        block = LinuxBlockBackend()
        backends[block.name] = block
        topology = LinuxStorageProof()
    if platform == "darwin":
        from recoverpy.lib.platforms.darwin.device import DarwinRawBackend
        from recoverpy.lib.platforms.darwin.iokit import DarwinNative
        from recoverpy.lib.platforms.darwin.proof import DarwinStorageProof

        try:
            native = DarwinNative()
        except (OSError, AttributeError):
            native = None  # images still work; raw sources stay unavailable
        if native is not None:
            darwin_raw = DarwinRawBackend(lambda: native)
            backends[darwin_raw.name] = darwin_raw
            topology = DarwinStorageProof(native)
    if platform == "win32":
        from recoverpy.lib.platforms.windows.destination import WindowsDestination
        from recoverpy.lib.platforms.windows.device import WindowsRawBackend
        from recoverpy.lib.platforms.windows.proof import WindowsStorageProof
        from recoverpy.lib.platforms.windows.win32 import Win32

        try:
            api = Win32()
        except (OSError, RuntimeError):
            api = None  # images still work; raw sources stay unavailable
        if api is not None:
            raw = WindowsRawBackend(lambda: api)
            backends[raw.name] = raw
            topology = WindowsStorageProof(api)
        destination: Destination = WindowsDestination(api=api)
    else:
        from recoverpy.lib.platforms.posix import PosixDestination

        destination = PosixDestination()
    storage = StorageService(backends, image_backend=image)
    return Controller(storage, export=ExportService(destination), topology=topology)


def launch(*, debug: bool, source: str | None = None) -> int:
    """Run the interactive application; return the process exit code.

    With `debug`, the redacted in-memory log is printed to stderr once the
    terminal is restored (it is never written to a file by RecoverPy).
    """
    ring = configure(debug)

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

    from recoverpy.lib.platforms import places
    from recoverpy.ui.app import RecoverpyApp

    sys.setswitchinterval(THREAD_SWITCH_SECONDS)
    controller = build_controller()
    app = RecoverpyApp(
        controller,
        advice=advice,
        initial_image=source,
        places=lambda: places.existing(sys.platform),
    )
    _quit_when_terminated(app)
    # A full garbage collection stops the animations for a tenth of a second: it
    # leaves out what is loaded, which stays until the end, and is rarer.
    gc.freeze()
    gc.set_threshold(*gc.get_threshold()[:2], FULL_COLLECTION_EVERY)
    try:
        app.run()
    finally:
        # The process exits only once every owned worker returned (§20.1).
        controller.shutdown()
        controller.wait_idle()
        if ring is not None:
            _print_debug_log(ring.snapshot())
    return app.return_code if app.return_code is not None else 0


def _quit_when_terminated(app: RecoverpyApp) -> None:
    """`kill` gives the terminal back as it was, and lets a save end. Asked a
    second time, or if a read never ends, it stops the process at once."""

    def terminated(number: int, _frame: object) -> None:
        signal.signal(number, signal.SIG_DFL)
        app.end_from_signal(number)

    signal.signal(signal.SIGTERM, terminated)


def _print_debug_log(records: tuple[str, ...]) -> None:
    stream = sys.stderr
    if stream is None:
        return
    print(f"RecoverPy debug log (last {len(records)} events, redacted):", file=stream)
    for record in records:
        print(record, file=stream)
