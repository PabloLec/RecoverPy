"""A real pseudo-terminal running one command, for the terminal smoke test.

`Terminal.start(argv, size)` gives a pty on Linux and macOS (`posix_pty.py`)
and a ConPTY on Windows (`conpty.py`); both expose the same few operations: type keys, wait for a text to
appear on the screen, wait for the exit code. The screen text is the
output stream with its escape sequences removed, which is enough to see a
label being drawn. Nothing here is shipped in the package.
"""

from __future__ import annotations

import re
import sys
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Sequence

ESCAPES = re.compile(
    rb"\x1b\[[0-?]*[ -/]*[@-~]"  # CSI
    rb"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC
    rb"|\x1b[@-Z\\-_]"  # other two-byte sequences
    rb"|[\x00-\x08\x0b-\x1f\x7f]"  # controls other than tab and newline
)


class TerminalError(RuntimeError):
    pass


class Terminal(ABC):
    """A command attached to a pseudo-terminal of `size` (columns, rows)."""

    def __init__(self) -> None:
        self._output = bytearray()
        self._lock = threading.Lock()

    @staticmethod
    def start(argv: Sequence[str], size: tuple[int, int]) -> Terminal:
        if sys.platform == "win32":
            from conpty import ConPtyTerminal

            return ConPtyTerminal(argv, size)
        from posix_pty import PosixTerminal

        return PosixTerminal(argv, size)

    # -------------------------------------------------------- for scenarios
    def mark(self) -> int:
        """Position in the output: `wait_for_text(since=mark)` ignores what
        was drawn before (a redraw after a resize repeats earlier labels)."""
        with self._lock:
            return len(self._output)

    def screen_text(self, since: int = 0) -> str:
        with self._lock:
            raw = bytes(self._output[since:])
        return ESCAPES.sub(b"", raw).decode("utf-8", "replace")

    def wait_for_text(self, text: str, timeout: float, since: int = 0) -> None:
        deadline = time.monotonic() + timeout
        while text not in self.screen_text(since):
            if time.monotonic() > deadline:
                tail = self.screen_text(since)[-1500:]
                raise TerminalError(f"{text!r} not shown after {timeout}s; screen ends with:\n{tail}")
            if self.exit_code() is not None:
                raise TerminalError(f"exited with {self.exit_code()} before showing {text!r}")
            time.sleep(0.05)

    def type(self, keys: str, pause: float = 0.2) -> None:
        self.write(keys.encode())
        time.sleep(pause)

    def wait_exit(self, timeout: float) -> int:
        deadline = time.monotonic() + timeout
        while (code := self.exit_code()) is None:
            if time.monotonic() > deadline:
                self.kill()
                raise TerminalError(f"still running after {timeout}s")
            time.sleep(0.05)
        return code

    def modes_changed(self) -> bool | None:
        """Has the application changed the terminal modes (raw input)? None
        where the terminal has no such modes."""
        return None

    def modes_restored(self) -> bool | None:
        """Are the terminal modes back to their initial state? None where
        the terminal has no such modes."""
        return None

    # ------------------------------------------------------- per platform
    def _received(self, data: bytes) -> None:
        with self._lock:
            self._output += data

    @abstractmethod
    def write(self, data: bytes) -> None: ...

    @abstractmethod
    def resize(self, size: tuple[int, int]) -> None:
        """Change the terminal to `size` (columns, rows), as a user would."""

    @abstractmethod
    def exit_code(self) -> int | None: ...

    def terminate(self) -> bool:
        """Ask the command to end, as `kill` does; False where nothing can."""
        return False

    @abstractmethod
    def kill(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...
