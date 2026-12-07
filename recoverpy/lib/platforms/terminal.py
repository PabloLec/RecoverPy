"""Interactive terminal preflight (reference §26.3).

Textual's POSIX driver reads stdin and draws on stderr; its Windows driver
reads stdin and draws on stdout. Before starting the TUI (and before any
discovery or source access) check that those exact streams are terminals, so
a redirected run fails fast with a short message instead of hanging.

Streams are injected so the check is testable without touching the real
process streams. On Windows, `isatty` is only a first indicator; the console
mode check (GetConsoleMode on both handles) belongs to the Windows adapter.
"""

from __future__ import annotations

from typing import Protocol


class _Stream(Protocol):
    def fileno(self) -> int: ...

    def isatty(self) -> bool: ...


NOT_A_TERMINAL_MESSAGE = (
    "RecoverPy needs an interactive terminal. "
    "Run it from a terminal window without redirecting its input or output."
)


def _is_terminal(stream: _Stream | None) -> bool:
    if stream is None:
        return False
    try:
        stream.fileno()
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        # Closed stream, no file descriptor or invalid descriptor.
        return False


def driver_streams_are_terminals(
    platform: str,
    stdin: _Stream | None,
    stdout: _Stream | None,
    stderr: _Stream | None,
) -> bool:
    """True when the streams the Textual driver uses on `platform` are TTYs."""
    output = stdout if platform == "win32" else stderr
    return _is_terminal(stdin) and _is_terminal(output)
