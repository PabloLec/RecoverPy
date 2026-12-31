"""Render RecoverPy screens to SVG on synthetic disks (works on any OS).

Usage: uv run python scripts/ui_preview.py [output_dir] [--theme NAME] [--size 120x36]
Nothing of this computer is shown: neither its disks nor its files.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "demo")]

# Render real colors even if the calling shell sets NO_COLOR (Textual would go monochrome).
os.environ.pop("NO_COLOR", None)
os.environ["COLORTERM"] = "truecolor"

from computer import DISKS as DEMO_DISKS
from computer import DemoDisks

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.storage.models import AccessState
from recoverpy.lib.storage.service import StorageService

QUERY = "DATABASE_URL"
# The disks of the demo, one of them mounted and one refused to show these states.
DISKS = tuple(
    disk._replace(access=AccessState.DENIED) if disk.label == "sda1" else disk for disk in DEMO_DISKS
)


def _sample_image(directory: Path) -> Path:
    """A disk image holding the files of the README demo (never a device)."""
    data = bytearray(1 << 20)
    for block, name in ((896, ".env.example"), (1999, ".env")):
        content = (ROOT / "demo" / "files" / "shop" / name).read_bytes()
        data[block * 512 : block * 512 + len(content)] = content
    path = directory / "usb-stick.img"
    path.write_bytes(bytes(data))
    return path


async def render(out: Path, theme: str | None, size: tuple[int, int], folder: Path) -> None:
    from textual.widgets import Input, TextArea

    from recoverpy.ui.app import RecoverpyApp
    from recoverpy.ui.screens.screen_path_picker import PathPickerScreen

    out.mkdir(parents=True, exist_ok=True)
    images = ImageBackend()
    storage = StorageService({"image": images, "demo": DemoDisks(DISKS)}, image_backend=images)
    home = folder / "sam"
    for name in ("Documents", "Music", "Pictures", "recovered"):
        (home / name).mkdir(parents=True)
    app = RecoverpyApp(Controller(storage), places=lambda: [str(home)])
    async with app.run_test(size=size) as pilot:
        if theme:
            app.theme = theme

        async def shot(name: str) -> None:
            await pilot.pause(0.6)
            app.save_screenshot(filename=f"{name}.svg", path=str(out))
            print(f"saved {out / (name + '.svg')}")

        await shot("1-start")
        app.screen.query_one("#search-input", TextArea).load_text(QUERY)
        app.screen.query_one("#source-list").focus()
        await pilot.press("down", "down", "down")
        await shot("1-device")
        app.screen.query_one("#search-input").focus()
        app.screen.query_one("#image-path-input", Input).value = str(_sample_image(folder))
        await shot("2-ready")
        await pilot.press("ctrl+s")
        await shot("3-results")
        await pilot.press("g", "f", *"shop")
        await shot("3-filter")
        await pilot.press("escape", "g")
        await pilot.press("down", "enter")
        await pilot.pause(0.3)
        await shot("4-block")
        await pilot.press("f")
        await shot("5-selected")
        await pilot.press("s")
        await shot("6-save")
        await app.push_screen(PathPickerScreen("directory", str(home)))
        await shot("7-folder")
        await pilot.press("escape")
        await pilot.press("f1")
        await shot("8-help")


def screen_size(text: str) -> tuple[int, int]:
    width, _, height = text.partition("x")
    return int(width), int(height)


def main() -> None:
    parser = argparse.ArgumentParser(description="Render every screen to SVG.")
    parser.add_argument("output", type=Path, nargs="?", default=ROOT / ".ui-preview")
    parser.add_argument("--theme", help="a Textual theme name")
    parser.add_argument("--size", type=screen_size, default=(120, 36), help="WIDTHxHEIGHT")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as scratch:
        asyncio.run(render(args.output, args.theme, args.size, Path(scratch)))


if __name__ == "__main__":
    main()
