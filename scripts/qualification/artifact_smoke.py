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
import os
import subprocess
import sys
import tempfile
from importlib import metadata, resources
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))  # driver.py, image_route.py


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
    check({"base.tcss", "screen-search.tcss"} <= set(names), f"{len(names)} style sheets")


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
    """A UTF-8 marker inside block 7, an ASCII one ending the last block."""
    from image_route import BLOCK, MarkedImage, check_image_route

    image = MarkedImage.create(
        work / "source.img",
        blocks=64,
        markers={BLOCK * 7 + 3: "smoke-marqué".encode(), BLOCK * 64 - 12: b"smoke-marque"},
    )
    out = work / "out"
    out.mkdir()
    check_image_route(sys.platform, image, "smoke-marqu", out)
    print("ok - image route: open, search, preview, save, source untouched")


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
