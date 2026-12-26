"""Runs a command in a terminal and gives it a mouse, which VHS does not have.

The tape types what the mouse does between « and », for example «Save  s»: the
pointer glides to the last place where the screen shows this text, and clicks.
The application receives real mouse events, so it reacts as for a person.

The terminal cursor marks where the pointer is: an underline, or a bar while the
button is down. VHS records the cursor in images of its own, in which draw.py
then replaces the mark by an arrow.

Usage: run.py COMMAND [ARGUMENT...]
"""

from __future__ import annotations

import math
import os
import pty
import re
import sys
import termios
import threading
import time
import tty

import pyte

Cell = tuple[int, int]  # column and row, from 0

ORDER = re.compile("«(.*?)»".encode())
UNFINISHED_ORDER = re.compile(b"\xc2(\xab.*)?$", re.DOTALL)
UNFINISHED_OUTPUT = re.compile(
    rb"(\x1b(\[[0-9:;<=>?$ ]*|[\]P_][^\x07\x1b]*)?|[\xc2-\xf4][\x80-\xbf]{0,2})$"
)
# Sequences that pyte would print as text.
PRIVATE = re.compile(rb"\x1b\[[<=>][0-9;:]*[a-zA-Z]")
# Asks for reports in pixels, while the events sent here count in cells.
PIXELS_QUERY = b"\x1b[?2048$p"

SAVE, RESTORE = b"\x1b7", b"\x1b8"
SHOW, HIDE = b"\x1b[?25h", b"\x1b[?25l"
BLOCK, UNDERLINE, BAR = b"\x1b[2 q", b"\x1b[4 q", b"\x1b[6 q"

STEP_SECONDS = 1 / 60
PRESS_SECONDS = 0.12
READ_SECONDS = 0.05


class Screen:
    """What the command shows, forwarded to the terminal with the pointer on it.

    It is forwarded at once and read apart: reading is slow, and would hold the
    animations back.
    """

    def __init__(self, columns: int, rows: int) -> None:
        self._screen = pyte.Screen(columns, rows)
        self._stream = pyte.ByteStream(self._screen)
        self._lock = threading.Lock()  # for what is written
        self._reading = threading.Lock()  # for the screen read from it
        self._unread = b""
        self._pending = b""
        self._mark = b""

    def show(self, output: bytes) -> None:
        with self._lock:
            output = self._pending + output
            unfinished = UNFINISHED_OUTPUT.search(output)
            end = unfinished.start() if unfinished and not is_character(unfinished[0]) else len(output)
            output, self._pending = output[:end], output[end:]
            output = output.replace(PIXELS_QUERY, b"")
            self._write(output)
            self._unread += output

    def read(self) -> None:
        """Catch up with what was forwarded."""
        with self._reading:
            with self._lock:
                output, self._unread = self._unread, b""
            self._stream.feed(PRIVATE.sub(b"", output))

    def point(self, cell: Cell, *, pressed: bool = False) -> None:
        column, row = cell
        with self._lock:
            position = f"\x1b[{row + 1};{column + 1}H".encode()
            mark = SAVE + position + (BAR if pressed else UNDERLINE) + SHOW
            self._write(b"", mark)

    def remove_pointer(self) -> None:
        with self._lock:
            self._write(BLOCK + SHOW, b"")

    def find(self, text: str) -> Cell:
        """Middle of the last place where the text is."""
        self.read()
        with self._reading:
            lines = list(self._screen.display)
        for row in reversed(range(len(lines))):
            column = lines[row].rfind(text)
            if column >= 0:
                return column + len(text) // 2, row
        raise LookupError(f"Nothing to click: {text!r} is not on the screen.")

    def _write(self, output: bytes, mark: bytes | None = None) -> None:
        # The command must find the cursor where it left it.
        before = HIDE + RESTORE if self._mark else b""
        if mark is not None:
            self._mark = mark
        write_all(1, before + output + self._mark)


class Mouse:
    """A hand that moves the pointer and clicks."""

    def __init__(self, screen: Screen, command: int, start: Cell) -> None:
        self._screen = screen
        self._command = command
        self._cell = start

    def click(self, text: str) -> None:
        self._glide(self._screen.find(text))
        time.sleep(0.06)
        self._screen.point(self._cell, pressed=True)
        self._send(0, "M")
        time.sleep(PRESS_SECONDS)
        self._send(0, "m")
        self._screen.point(self._cell)

    def _glide(self, target: Cell) -> None:
        """By the clock: a busy computer shows fewer steps, not a slower hand."""
        start, began = self._cell, time.monotonic()
        duration = glide_seconds(start, target)
        while self._cell != target:
            cell = on_the_way(start, target, min(1, (time.monotonic() - began) / duration))
            if cell != self._cell:
                self._cell = cell
                self._send(35, "M")
                self._screen.point(cell)
            time.sleep(STEP_SECONDS)

    def _send(self, button: int, kind: str) -> None:
        column, row = self._cell
        write_all(self._command, f"\x1b[<{button};{column + 1};{row + 1}{kind}".encode())


def glide_seconds(start: Cell, target: Cell) -> float:
    """A hand goes faster when it goes far."""
    # A cell is about twice as high as wide.
    distance = math.hypot(target[0] - start[0], (target[1] - start[1]) * 2)
    return min(0.5, 0.2 + distance / 300)


def on_the_way(start: Cell, target: Cell, progress: float) -> Cell:
    """Slow, fast, slow, along a slight arc."""
    across, down = target[0] - start[0], target[1] - start[1]
    done = (1 - math.cos(math.pi * progress)) / 2
    bend = 0.06 * math.sin(math.pi * done)
    return (
        round(start[0] + across * done + down * 2 * bend),
        round(start[1] + down * done - abs(across) / 2 * bend),
    )


def is_character(data: bytes) -> bool:
    try:
        return len(data.decode()) == 1 and data[0] >= 0xC2
    except UnicodeDecodeError:
        return False


def write_all(descriptor: int, data: bytes) -> None:
    while data:
        data = data[os.write(descriptor, data):]


def forward_output(command: int, screen: Screen) -> None:
    while True:
        try:
            output = os.read(command, 65536)
        except OSError:  # the command has exited
            return
        if not output:
            return
        screen.show(output)


def keep_reading(screen: Screen) -> None:
    """Little by little, so that nothing is left to read when a click comes."""
    while True:
        screen.read()
        time.sleep(READ_SECONDS)


def follow_tape(command: int, mouse: Mouse) -> None:
    """Sends the keys to the command and obeys the orders for the mouse."""
    pending = b""
    while typed := os.read(0, 4096):
        pending += typed
        while order := ORDER.search(pending):
            write_all(command, pending[: order.start()])
            pending = pending[order.end():]
            mouse.click(order[1].decode())
        unfinished = UNFINISHED_ORDER.search(pending)
        end = unfinished.start() if unfinished else len(pending)
        write_all(command, pending[:end])
        pending = pending[end:]


def main(argv: list[str]) -> int:
    size = os.get_terminal_size()
    process, command = pty.fork()
    if process == 0:
        os.execvp(argv[0], argv)
    termios.tcsetwinsize(command, (size.lines, size.columns))
    screen = Screen(size.columns, size.lines)
    mouse = Mouse(screen, command, (size.columns * 3 // 4, size.lines - 4))

    def obey() -> None:
        try:
            follow_tape(command, mouse)
        except OSError:  # the command has exited
            pass
        except LookupError as error:
            os.kill(process, 15)
            print(f"\r\n{error}", file=sys.stderr)

    modes = termios.tcgetattr(0)
    tty.setraw(0)
    try:
        threading.Thread(target=obey, daemon=True).start()
        threading.Thread(target=keep_reading, args=(screen,), daemon=True).start()
        forward_output(command, screen)
        screen.remove_pointer()
    finally:
        termios.tcsetattr(0, termios.TCSADRAIN, modes)
    return os.waitstatus_to_exitcode(os.waitpid(process, 0)[1])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
