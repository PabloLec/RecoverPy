"""Smoke test of an installed RecoverPy artifact (reference §20.8, gate G7).

Run with the interpreter of a fresh environment where the wheel or sdist was
installed, from an empty working directory outside the checkout:

    <env-python> -I artifact_smoke.py --version 3.0.0a1 --checkout <repo>

It proves that the installed package (not the checkout) imports, exposes
its metadata, entry points and CSS, mounts the Textual app headless, and
runs the real image route of this platform: open an image file, search,
preview, add and save, then compares the saved bytes and checks the source
file is untouched. It never discovers or opens a device.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import subprocess
import sys
import tempfile
from importlib import metadata, resources
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))  # driver.py


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"FAIL: {message}")
    print(f"ok - {message}")


def installed(expected: str, checkout: Path | None) -> None:
    import recoverpy

    location = Path(recoverpy.__file__).resolve()
    if checkout is not None:
        check(checkout.resolve() not in location.parents, f"imported from {location.parent}")
    check(metadata.version("recoverpy") == expected, f"metadata version {expected}")
    css = resources.files("recoverpy.ui.css")
    names = sorted(p.name for p in css.iterdir() if p.name.endswith((".css", ".tcss")))
    check("screen-search.css" in names and len(names) >= 7, f"{len(names)} CSS files")


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, check=False, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL
    )


def entry_points(expected: str) -> None:
    folder = Path(sys.executable).parent
    script = folder / ("recoverpy.exe" if os.name == "nt" else "recoverpy")
    for command in ([str(script)], [sys.executable, "-m", "recoverpy"]):
        shown = run([*command, "--help"])
        check(shown.returncode == 0 and "recoverpy" in shown.stdout, f"{command[-1]} --help")
        version = run([*command, "--version"])
        check(version.stdout.strip() == f"recoverpy {expected}", f"{command[-1]} --version")
    refused = run([str(script), "--source", "x"])
    check(refused.returncode == 2, "non-terminal launch refused with exit code 2")


def image_route(work: Path) -> None:
    """Open a synthetic image, find both markers, save the last block."""
    from driver import AppDriver, expect

    from recoverpy.lib.export.models import SaveKind

    image = SmokeImage.create(work / "source.img")
    out = work / "out"
    out.mkdir()
    with AppDriver.for_platform(sys.platform) as app:
        app.open_image(image.path)
        hits = app.search("smoke-marqu")
        expect([hit.block_index for hit in hits] == image.marked_blocks, "hits")
        last = app.preview(hits[-1])
        expect(last == image.block(image.marked_blocks[-1]), "last block preview")
        app.select()
        outcome = app.save(out)
        expect(outcome.kind is SaveKind.SAVED, f"save: {outcome.kind}")
        expect(Path(str(outcome.path)).read_bytes() == last, "saved bytes")
    expect(image.unchanged(), "source image modified")
    print("ok - image route: open, search, preview, save, source untouched")


class SmokeImage:
    """A 64-block image with one UTF-8 marker and one ending the last block."""

    BLOCK = 512

    def __init__(self, path: Path, data: bytes) -> None:
        self.path = path
        self.data = data
        self.marked_blocks = [7, 63]
        self._digest = hashlib.sha256(data).hexdigest()

    @classmethod
    def create(cls, path: Path) -> SmokeImage:
        data = bytearray(b"." * (cls.BLOCK * 64))
        multibyte = "smoke-marqué".encode()
        data[cls.BLOCK * 7 + 3 : cls.BLOCK * 7 + 3 + len(multibyte)] = multibyte
        data[cls.BLOCK * 64 - 12 :] = b"smoke-marque"
        path.write_bytes(bytes(data))
        return cls(path, bytes(data))

    def block(self, index: int) -> bytes:
        return self.data[index * self.BLOCK : (index + 1) * self.BLOCK]

    def unchanged(self) -> bool:
        return hashlib.sha256(self.path.read_bytes()).hexdigest() == self._digest


def app_mounts() -> None:
    from recoverpy.bootstrap import build_controller
    from recoverpy.ui.app import RecoverpyApp

    async def run() -> str:
        app = RecoverpyApp(build_controller())
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            return app.screen.name or ""

    check(asyncio.run(run()) == "params", "app mounts headless with packaged CSS")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--checkout", type=Path)
    args = parser.parse_args()
    start = os.getcwd()
    with tempfile.TemporaryDirectory() as folder:
        os.chdir(folder)
        try:
            installed(args.version, args.checkout)
            entry_points(args.version)
            image_route(Path(folder))
            app_mounts()
        finally:
            os.chdir(start)  # Windows cannot remove the current directory
    print("artifact smoke PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
