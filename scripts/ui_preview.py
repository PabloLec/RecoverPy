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
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Render real colors even if the calling shell sets NO_COLOR (Textual would go monochrome).
os.environ.pop("NO_COLOR", None)
os.environ["COLORTERM"] = "truecolor"

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.storage.models import (
    AccessState,
    DiscoveryReport,
    MountState,
    SourceKind,
)
from recoverpy.lib.storage.service import StorageService

GIB = 1 << 30
QUERY = "the night we met"
DISKS = (
    # label, kind, size, filesystem, mount point, access
    ("nvme0n1", SourceKind.PHYSICAL_DISK, 953 * GIB, None, None, AccessState.AVAILABLE),
    ("nvme0n1p1", SourceKind.PARTITION, GIB, "vfat", "/boot/efi", AccessState.AVAILABLE),
    ("nvme0n1p2", SourceKind.PARTITION, 952 * GIB, "ext4", "/", AccessState.AVAILABLE),
    ("sda", SourceKind.PHYSICAL_DISK, 1863 * GIB, None, None, AccessState.AVAILABLE),
    ("sda1", SourceKind.PARTITION, 1863 * GIB, "ntfs", None, AccessState.DENIED),
    ("sdb", SourceKind.PHYSICAL_DISK, 58 * GIB, None, None, AccessState.AVAILABLE),
    ("sdb1", SourceKind.PARTITION, 58 * GIB, "exfat", None, AccessState.AVAILABLE),
)


class PreviewDisks(ImageBackend):
    """Listed only: no preview opens them."""

    name = "preview"

    def discover(self, generation: int) -> DiscoveryReport:
        base = self.describe("/preview", generation)
        return DiscoveryReport(
            generation,
            tuple(
                replace(
                    base,
                    backend=self.name,
                    source_id=f"preview-{generation}-{index}",
                    label=label,
                    kind=kind,
                    size_hint=size,
                    filesystem=filesystem,
                    mount_state=MountState.MOUNTED if mount else MountState.UNMOUNTED,
                    mount_points=(mount,) if mount else (),
                    access=access,
                )
                for index, (label, kind, size, filesystem, mount, access) in enumerate(DISKS)
            ),
        )


def _sample_image(directory: Path) -> Path:
    """A disk image holding the files of the README demo (never a device)."""
    data = bytearray(1 << 20)
    for block, name in ((896, "speech-draft.txt"), (1999, "wedding-speech.txt")):
        content = (ROOT / "demo" / "files" / name).read_bytes()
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
    storage = StorageService({"image": images, "preview": PreviewDisks()}, image_backend=images)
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
        await pilot.press("down", "enter")
        await pilot.pause(0.3)
        await shot("4-block")
        await pilot.press("a")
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
