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
import time
from importlib import metadata, resources
from pathlib import Path


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"FAIL: {message}")
    print(f"ok - {message}")


def wait(predicate, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise SystemExit("FAIL: timeout")
        time.sleep(0.01)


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
    from recoverpy.bootstrap import build_controller
    from recoverpy.lib.application.models import SourcePhase
    from recoverpy.lib.export.models import ExportFormat, SaveKind
    from recoverpy.lib.search.models import ScanState

    block = 512
    data = bytearray(b"." * (block * 64))
    marker = "smoke-marqué".encode()  # multi-byte UTF-8
    data[block * 7 + 3 : block * 7 + 3 + len(marker)] = marker
    data[block * 63 + 500 : block * 63 + 512] = b"smoke-marque"
    image = work / "source.img"
    image.write_bytes(bytes(data))
    before = hashlib.sha256(image.read_bytes()).hexdigest()
    out = work / "out"
    out.mkdir()

    controller = build_controller()
    try:
        check(controller.open_image(str(image)), "image open started")
        wait(lambda: controller.poll().phase is not SourcePhase.OPENING)
        check(controller.poll().phase is SourcePhase.OPEN, "image opened")
        check(controller.start_search("smoke-marqu"), "search started")
        wait(lambda: (s := controller.poll()).run is not None and s.run.state.terminal)
        check(controller.poll().run.state is ScanState.COMPLETED, "search completed")
        page = controller.page(0)
        check(page is not None and [h.block_index for h in page.rows] == [7, 63], "hits")
        hit = page.rows[1]
        controller.request_preview(hit.block_index, hit)
        wait(lambda: controller.poll().preview is not None)
        check(controller.poll().preview.data == bytes(data[block * 63 :]), "last block preview")
        controller.add_preview_to_selection()
        check(controller.save_selection(str(out), ExportFormat.BINARY).value == "started", "save")
        wait(lambda: controller.poll().save_outcome is not None)
        outcome = controller.poll().save_outcome
        check(outcome.kind is SaveKind.SAVED, "saved")
        check(Path(outcome.path).read_bytes() == bytes(data[block * 63 :]), "exact bytes")
    finally:
        controller.shutdown()
        controller.wait_idle(10)
    check(hashlib.sha256(image.read_bytes()).hexdigest() == before, "source untouched")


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
