"""Smoke test of the installed `recoverpy` command in a real terminal (G7).

Run with the interpreter of the environment where the artifact is installed:

    <env-python> -I terminal_smoke.py

The command starts in a pseudo-terminal (pty on Linux and macOS, ConPTY on
Windows) on a synthetic image, exactly as a user would launch it: the
first screen is drawn, a search typed and started with Ctrl+S runs to its
end, and Ctrl+Q quits with exit code 0. On POSIX the terminal modes must
be restored afterwards.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))  # terminals.py and its backends

from terminals import Terminal

SIZE = (120, 40)
MARKER = "terminal-smoke-marker"
STEP_TIMEOUT = 60.0


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"FAIL: {message}")
    print(f"ok - {message}")


def synthetic_image(folder: Path) -> Path:
    data = bytearray(b"." * (512 * 32))
    data[512 * 5 + 7 : 512 * 5 + 7 + len(MARKER)] = MARKER.encode()
    path = folder / "terminal.img"
    path.write_bytes(bytes(data))
    return path


def installed_command() -> str:
    folder = Path(sys.executable).parent
    return str(folder / ("recoverpy.exe" if os.name == "nt" else "recoverpy"))


def run(image: Path) -> None:
    terminal = Terminal.start([installed_command(), "--source", str(image)], SIZE)
    try:
        terminal.wait_for_text("Start search", STEP_TIMEOUT)
        check(True, "first screen drawn in a real terminal")
        changed = terminal.modes_changed()
        if changed is not None:
            check(changed, "terminal switched to the application's modes")
        terminal.type(MARKER)
        terminal.type("\x13")  # Ctrl+S
        terminal.wait_for_text("Search completed", STEP_TIMEOUT)
        check(True, "search typed, started with Ctrl+S and completed")
        terminal.type("\x11")  # Ctrl+Q
        check(terminal.wait_exit(STEP_TIMEOUT) == 0, "Ctrl+Q quits with exit code 0")
        restored = terminal.modes_restored()
        if restored is not None:
            check(restored, "terminal modes restored")
    finally:
        terminal.close()


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        run(synthetic_image(Path(folder)))
    print("terminal smoke PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
