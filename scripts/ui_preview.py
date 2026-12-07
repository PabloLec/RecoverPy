"""Render RecoverPy screens to SVG on a synthetic disk image (works on any OS).

Usage: uv run python scripts/ui_preview.py [output_dir] [--theme NAME] [--size 120x36]
Produces one SVG per screen: params, search, result, save, path_picker, modal.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Render real colors even if the calling shell sets NO_COLOR (Textual would go monochrome).
os.environ.pop("NO_COLOR", None)
os.environ["COLORTERM"] = "truecolor"

BLOCK = 512
SAMPLE = (
    b"Lorem ipsum dolor sit amet, consectetur adipiscing elit.\n"
    b"Sed do eiusmod tempor incididunt ut labore et dolore magna aliqua.\n"
)


def _sample_image(directory: Path) -> Path:
    """A small synthetic disk image with a few text fragments (never a device)."""
    data = bytearray(BLOCK * 64)
    for block in (3, 4, 17, 40):
        start = block * BLOCK + 32
        data[start : start + len(SAMPLE)] = SAMPLE
    path = directory / "sample.img"
    path.write_bytes(bytes(data))
    return path


async def render(out: Path, theme: str | None, size: tuple[int, int], image: Path) -> None:
    from recoverpy.bootstrap import build_controller
    from recoverpy.ui.app import RecoverpyApp

    out.mkdir(parents=True, exist_ok=True)
    app = RecoverpyApp(build_controller(), initial_image=str(image))
    async with app.run_test(size=size) as pilot:
        if theme:
            app.theme = theme

        def shot(name: str) -> None:
            app.save_screenshot(filename=f"{name}.svg", path=str(out))
            print(f"saved {out / (name + '.svg')}")

        await pilot.pause(0.4)
        shot("params_intro")  # Mid-animation frame: logo being "recovered".
        await pilot.pause(1.0)

        shot("params")
        app.screen.query_one("#search-input").load_text("Lorem ipsum")
        await pilot.pause(0.3)
        shot("params_filled")
        await pilot.press("ctrl+s")
        await pilot.pause(1.5)
        shot("search")
        if app.screen.query("ListItem"):
            await pilot.press("o")
            await pilot.pause(0.6)
            await pilot.press("a")
            await pilot.pause(0.3)
            shot("result")
            await pilot.press("s")
            await pilot.pause(0.5)
            shot("save")
            await pilot.press("e")
            await pilot.pause(0.8)
            shot("path_picker")
            await pilot.press("escape")
            await pilot.pause(0.3)
        await app.action_show_keyboard_help()
        await pilot.pause(0.5)
        shot("modal")


def main() -> None:
    args = sys.argv[1:]
    theme = None
    size = (120, 36)
    if "--theme" in args:
        i = args.index("--theme")
        theme = args[i + 1]
        del args[i : i + 2]
    if "--size" in args:
        i = args.index("--size")
        w, h = args[i + 1].split("x")
        size = (int(w), int(h))
        del args[i : i + 2]
    out = Path(args[0]) if args else ROOT / ".ui-preview"
    with tempfile.TemporaryDirectory() as scratch:
        asyncio.run(render(out, theme, size, _sample_image(Path(scratch))))


if __name__ == "__main__":
    main()
