"""A pty running one command, for the terminal smoke on Linux and macOS."""

from __future__ import annotations

import fcntl
import os
import struct
import subprocess
import termios
import threading
from collections.abc import Sequence

from terminals import Terminal


class PosixTerminal(Terminal):
    """The command is a session leader whose controlling terminal is the pty."""

    def __init__(self, argv: Sequence[str], size: tuple[int, int]) -> None:
        super().__init__()
        self._master, self._slave = os.openpty()
        self._set_size(size)
        self._initial_modes = self._modes()

        def take_controlling_terminal() -> None:
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        environment = {**os.environ, "TERM": "xterm-256color"}
        self._process = subprocess.Popen(
            list(argv), stdin=self._slave, stdout=self._slave, stderr=self._slave,
            env=environment, start_new_session=True,
            preexec_fn=take_controlling_terminal,  # noqa: PLW1509 - no other thread runs yet
        )
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _set_size(self, size: tuple[int, int]) -> None:
        columns, rows = size
        fcntl.ioctl(self._slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))

    def resize(self, size: tuple[int, int]) -> None:
        # The kernel sends SIGWINCH to the foreground process group of the pty.
        self._set_size(size)

    def _read(self) -> None:
        while True:
            try:
                data = os.read(self._master, 65536)
            except OSError:  # EIO once the last slave descriptor is closed
                return
            if not data:
                return
            self._received(data)

    def _modes(self) -> list[object]:
        # Through the master side: macOS revokes the slave side once the
        # process that controlled it has exited.
        return termios.tcgetattr(self._master)

    def modes_changed(self) -> bool:
        return self._modes() != self._initial_modes

    def modes_restored(self) -> bool:
        return self._modes() == self._initial_modes

    def write(self, data: bytes) -> None:
        os.write(self._master, data)

    def exit_code(self) -> int | None:
        return self._process.poll()

    def terminate(self) -> bool:
        self._process.terminate()
        return True

    def kill(self) -> None:
        self._process.kill()

    def close(self) -> None:
        os.close(self._slave)
        self._reader.join(5)
        os.close(self._master)
