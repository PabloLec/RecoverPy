"""Smoke test of the installed `recoverpy` command in a real terminal (G7).

Run with the interpreter of the environment where the artifact is installed:

    <env-python> -I terminal_smoke.py

The command starts in a pseudo-terminal (pty on Linux and macOS, ConPTY on
Windows) on a synthetic image, exactly as a user would launch it: the
first screen is drawn, F1 opens the keyboard help and Escape closes it, a
non-ASCII query typed and started with Ctrl+S runs to its end, the screen
is redrawn after resizes down to 40x12, and Ctrl+Q quits with exit code 0.
On POSIX the terminal modes must be restored afterwards, also when a signal
ends the command.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))  # terminals.py and its backends

from terminals import Terminal

SIZE = (120, 40)
MARKER = "terminal-smoke-café-日本"
STEP_TIMEOUT = 60.0


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"FAIL: {message}")
    print(f"ok - {message}")


def synthetic_image(folder: Path) -> Path:
    data = bytearray(b"." * (512 * 32))
    marker = MARKER.encode()
    data[512 * 5 + 7 : 512 * 5 + 7 + len(marker)] = marker
    path = folder / "terminal.img"
    path.write_bytes(bytes(data))
    return path


def installed_command() -> str:
    folder = Path(sys.executable).parent
    return str(folder / ("recoverpy.exe" if os.name == "nt" else "recoverpy"))


def run(image: Path) -> None:
    terminal = Terminal.start([installed_command(), "--source", str(image)], SIZE)
    try:
        terminal.wait_for_text("UTF-8", STEP_TIMEOUT)
        check(True, "first screen drawn in a real terminal")
        changed = terminal.modes_changed()
        if changed is not None:
            check(changed, "terminal switched to the application's modes")
        mark = terminal.mark()
        terminal.type("\x1bOP")  # F1
        terminal.wait_for_text("Keyboard shortcuts", STEP_TIMEOUT, since=mark)
        mark = terminal.mark()
        terminal.type("\x1b", pause=0.6)  # Escape (alone, not a sequence prefix)
        terminal.wait_for_text("UTF-8", STEP_TIMEOUT, since=mark)  # screen redrawn
        check(True, "F1 opens the keyboard help, Escape closes it")
        mark = terminal.mark()
        terminal.type(MARKER)
        terminal.wait_for_text(MARKER[:18], STEP_TIMEOUT, since=mark)  # echoed in the query
        terminal.type("\x13")  # Ctrl+S
        terminal.wait_for_text("Completed", STEP_TIMEOUT)
        # The dot comes before the text on the disk: this is the result, not the query.
        terminal.wait_for_text("." + MARKER[:18], STEP_TIMEOUT)
        check(True, "non-ASCII search typed, started with Ctrl+S, found its one match")
        for size in ((80, 24), (40, 12), SIZE):
            mark = terminal.mark()
            terminal.resize(size)
            terminal.wait_for_text("Completed", STEP_TIMEOUT, since=mark)
        check(True, "screen redrawn after resizes to 80x24, 40x12 and back")
        terminal.type("\x11")  # Ctrl+Q
        check(terminal.wait_exit(STEP_TIMEOUT) == 0, "Ctrl+Q quits with exit code 0")
        restored = terminal.modes_restored()
        if restored is not None:
            check(restored, "terminal modes restored")
    finally:
        terminal.close()


def run_until_terminated(image: Path) -> None:
    terminal = Terminal.start([installed_command(), "--source", str(image)], SIZE)
    try:
        terminal.wait_for_text("UTF-8", STEP_TIMEOUT)
        if not terminal.terminate():
            terminal.kill()
            return
        check(terminal.wait_exit(STEP_TIMEOUT) == 128 + 15, "ended by a termination signal")
        check(terminal.modes_restored() is not False, "terminal modes restored after the signal")
    finally:
        terminal.close()


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        image = synthetic_image(Path(folder))
        run(image)
        run_until_terminated(image)
    print("terminal smoke PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
