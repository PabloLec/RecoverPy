"""Render RecoverPy screens to SVG with mocked devices (works on any OS).

Usage: uv run python scripts/ui_preview.py [output_dir] [--theme NAME] [--size 120x36]
Produces one SVG per screen: params, search, result, save, path_edit, modal.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Render real colors even if the calling shell sets NO_COLOR (Textual would go monochrome).
os.environ.pop("NO_COLOR", None)
os.environ["COLORTERM"] = "truecolor"

if not hasattr(os, "geteuid"):  # Windows
    os.geteuid = lambda: 0  # type: ignore[attr-defined]
for _linux_only in ("fcntl",):
    try:
        __import__(_linux_only)
    except ModuleNotFoundError:
        sys.modules[_linux_only] = MagicMock()

from recoverpy.lib.storage.block_device_metadata import DeviceInfo  # noqa: E402
from tests.fixtures import (mock_block_reader, mock_device_discovery,  # noqa: E402
                            mock_scan_hits)

BLOCK = 4096
DEVICE = DeviceInfo(
    size_bytes=1024 * 1024,
    logical_sector_size=BLOCK,
    physical_sector_size=BLOCK,
    read_only=False,
    is_block_device=True,
)

PATCHES = {
    "recoverpy.lib.search.search_engine.iter_scan_hits": dict(new=mock_scan_hits.mock_iter_scan_hits),
    "recoverpy.lib.search.search_engine.read_block": dict(side_effect=mock_block_reader.mock_read_block_output),
    "recoverpy.lib.search.search_engine.get_device_info": dict(return_value=DEVICE),
    "recoverpy.ui.screens.screen_result.read_block": dict(side_effect=mock_block_reader.mock_read_block_output),
    "recoverpy.lib.storage.block_device_inventory._read_proc_mounts": dict(return_value=mock_device_discovery.MOCK_PROC_MOUNTS),
    "recoverpy.lib.storage.block_device_inventory._read_proc_partition_sizes": dict(return_value=mock_device_discovery.MOCK_PROC_PARTITION_SIZES),
    "recoverpy.lib.storage.block_device_inventory._list_block_devices": dict(return_value=mock_device_discovery.MOCK_BLOCK_DEVICES),
    "recoverpy.lib.storage.block_device_inventory._read_device_type": dict(side_effect=mock_device_discovery.mock_read_device_type),
    "recoverpy.models.search_params.get_block_size": dict(new=MagicMock(return_value=BLOCK)),
    "recoverpy.lib.env_check._is_user_root": dict(new=MagicMock(return_value=True)),
    "recoverpy.lib.env_check._is_linux": dict(new=MagicMock(return_value=True)),
}


async def render(out: Path, theme: str | None, size: tuple[int, int]) -> None:
    from recoverpy.ui.app import RecoverpyApp

    out.mkdir(parents=True, exist_ok=True)
    app = RecoverpyApp()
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
        for char in "Lorem":
            await pilot.press(char)
        first = next(iter(app.screen.query("ListItem").results()))
        await pilot.click(f"#{first.id}")
        await pilot.pause(0.3)
        shot("params_filled")
        await pilot.press("enter")
        await pilot.pause(1.5)
        shot("search")
        items = list(app.screen.query("ListItem").results())
        if items:
            await pilot.click(f"#{items[0].id}")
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
            shot("path_edit")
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
    patchers = [patch(target, **kwargs) for target, kwargs in PATCHES.items()]
    for p in patchers:
        p.start()
    try:
        asyncio.run(render(out, theme, size))
    finally:
        for p in patchers:
            p.stop()


if __name__ == "__main__":
    main()
