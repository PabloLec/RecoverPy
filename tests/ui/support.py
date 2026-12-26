"""Helpers shared by the TUI tests (real temporary images, no mock)."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from pathlib import Path

from textual.widgets import TextArea

from recoverpy.bootstrap import build_controller
from recoverpy.lib.application.controller import Controller
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.ui.app import RecoverpyApp
from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.screens.screen_result import ResultScreen
from recoverpy.ui.screens.screen_save import SaveScreen
from recoverpy.ui.screens.screen_search import SearchScreen

BLOCK = 512
NEEDLE = b"Lorem ipsum dolor"


def make_image(tmp_path: Path, payload: bytes = NEEDLE, at_block: int = 3) -> Path:
    data = bytearray(b"\x00" * (BLOCK * 8))
    start = at_block * BLOCK + 10
    data[start : start + len(payload)] = payload
    path = tmp_path / "disk.img"
    path.write_bytes(bytes(data))
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def until(pilot, condition: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        await pilot.pause(0.05)


async def in_place(pilot) -> None:
    """Wait for the end of the entrance of the screen, however slow the machine."""
    screen = pilot.app.screen
    await until(
        pilot,
        lambda: screen.settled
        and all(card.styles.opacity == 1 for card in screen.query(".card")),
    )
    await pilot.pause()


def images_controller() -> Controller:
    """The real controller, without the devices of the machine: a click that lands
    on the wrong row must never open one."""
    controller = build_controller()
    backends = controller._storage._backends
    for name in set(backends) - {ImageBackend().name}:
        del backends[name]
    return controller


def make_app(image: Path | None = None) -> RecoverpyApp:
    return RecoverpyApp(images_controller(), initial_image=str(image) if image else None)


async def start_search(pilot, text: str = "Lorem ipsum") -> SearchScreen:
    app = pilot.app
    app.screen.query_one("#search-input", TextArea).load_text(text)
    await pilot.pause()
    await pilot.press("ctrl+s")
    await until(pilot, lambda: isinstance(app.screen, SearchScreen))
    screen = app.screen
    await until(pilot, lambda: screen._run is not None and screen._run.state.terminal)
    return screen


async def open_first_result(pilot) -> ResultScreen:
    app = pilot.app
    await until(pilot, lambda: app.screen._result_list.selected_hit() is not None)
    await pilot.press("enter")
    await until(pilot, lambda: isinstance(app.screen, ResultScreen))
    screen = app.screen
    await until(pilot, lambda: screen._preview is not None)
    return screen


async def add_shown_block(pilot, count: int = 1) -> None:
    """Press `a` on the block view and wait until the screen, not only the
    controller, shows `count` selected blocks (Save is then enabled)."""
    app = pilot.app
    await pilot.press("a")
    await until(pilot, lambda: app.controller.selection.summary().count == count)
    screen = app.screen
    await until(pilot, lambda: screen.check_action("save", ()) is True)


async def choose_folder(pilot, folder: Path) -> None:
    app = pilot.app
    await pilot.press("e")
    await until(pilot, lambda: isinstance(app.screen, PathPickerScreen))
    app.screen.dismiss(str(folder))
    await until(pilot, lambda: isinstance(app.screen, SaveScreen))
    await pilot.pause()


