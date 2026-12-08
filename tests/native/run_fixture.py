"""Native raw qualification on a disposable GitHub-hosted runner (G3–G5).

Creates its own fresh synthetic fixture (no device or image argument is
accepted), attaches it read-only with the OS tool (losetup, hdiutil, or
Mount-DiskImage for a fixed VHD), attests that the attached device is backed
by that file, then runs the RecoverPy route of `raw_route.py` on it and
detaches only the attested device. The fixture file hash must be unchanged
at the end. External commands are test tooling only; RecoverPy itself
never runs one.

Linux/macOS: run as root (`sudo`). Windows: an elevated runner token.
Writes `$RUNNER_TEMP/recoverpy-native-report.json`.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from attest import check, mac_attestation, path_match, win_attestation
from raw_route import run

FIXTURE = "gpt-512.img"

# No input interpolated into a command string.
PS = r"""param([string]$Fixture, [string]$Mode)
$ErrorActionPreference = 'Stop'
if ($Mode -eq 'attach') {
    Mount-DiskImage -ImagePath $Fixture -Access ReadOnly -NoDriveLetter -ErrorAction Stop | Out-Null
}
$image = @(Get-DiskImage -ImagePath $Fixture -ErrorAction Stop)
if ($image.Count -ne 1) { throw 'ambiguous disk image' }
if ($Mode -eq 'detach') {
    if ($image[0].Attached -eq $true) {
        if ([IO.Path]::GetFullPath($image[0].ImagePath) -ne [IO.Path]::GetFullPath($Fixture)) {
            throw 'unexpected image path'
        }
        Dismount-DiskImage -ImagePath $Fixture -ErrorAction Stop | Out-Null
    }
    exit 0
}
if ($Mode -ne 'attach') { throw 'bad mode' }
$disks = @($image[0] | Get-Disk -ErrorAction Stop)
if ($disks.Count -ne 1) { throw 'ambiguous disk' }
$d = $disks[0]
[ordered]@{
  image_path=$image[0].ImagePath; attached=$image[0].Attached;
  is_boot=$d.IsBoot; is_system=$d.IsSystem; is_read_only=$d.IsReadOnly;
  size=$d.Size; disk_number=$d.Number; partition_style=[string]$d.PartitionStyle
} | ConvertTo-Json -Compress
"""


def command(args: list[object], timeout: int = 120) -> bytes:
    done = subprocess.run(
        [str(x) for x in args], check=False, capture_output=True, timeout=timeout
    )
    if done.returncode:
        detail = done.stderr.decode("utf-8", "replace").replace("\n", " ")[:384]
        raise RuntimeError(f"{Path(str(args[0])).name} exit {done.returncode}: {detail}")
    check(len(done.stdout) <= 16 << 20, "tool output cap")
    return done.stdout


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def finish(cleanup, report: dict) -> None:
    primary = sys.exc_info()[1]
    try:
        cleanup()
        report["detached"] = True
    except Exception as error:
        report["cleanup_error"] = f"{type(error).__name__}: {error}"[:512]
        if primary is None:
            raise


def validate_loop(dev: str, fixture: Path) -> None:
    check(re.fullmatch(r"/dev/loop[0-9]+", dev) is not None, "bad loop locator")
    info = Path("/sys/class/block") / Path(dev).name
    backing = (info / "loop/backing_file").read_text().rstrip("\n")
    check(path_match(backing, fixture), "loop backing mismatch")
    check((info / "ro").read_text().strip() == "1", "loop not read-only")
    check(
        (info / "loop/offset").read_text().strip() == "0"
        and (info / "loop/sizelimit").read_text().strip() == "0",
        "unexpected loop range",
    )
    check(stat.S_ISBLK(os.stat(dev, follow_symlinks=False).st_mode), "not a block device")


def settle(dev_node: str) -> None:
    for _ in range(50):
        if os.path.exists(dev_node):
            return
        time.sleep(0.1)
    raise RuntimeError(f"{dev_node} did not appear")


def linux(directory: Path, markers: dict, report: dict) -> None:
    fixture = directory / FIXTURE
    dev = None
    try:
        dev = command(
            ["losetup", "--find", "--show", "--read-only", "--partscan", "--sector-size", "512", fixture]
        ).decode("ascii").strip()
        report["phase"] = "ATTEST"
        validate_loop(dev, fixture)
        settle(dev + "p2")
        report["locator"] = dev
        report["phase"] = "ROUTE"
        report["route"] = run(
            sys.platform,
            lambda s: s.locator == dev,
            lambda s: s.locator == dev + "p2",
            fixture,
            markers,
            directory.parent,
        )
        report["phase"] = "UNPRIVILEGED"
        user = os.environ.get("SUDO_USER")
        check(bool(user) and user != "root", "no unprivileged user to test with")
        report["unprivileged"] = unprivileged(user, dev)
    finally:
        if dev:
            def cleanup() -> None:
                validate_loop(dev, fixture)
                command(["losetup", "--detach", dev])

            finish(cleanup, report)


def macos(directory: Path, markers: dict, report: dict) -> None:
    fixture = directory / FIXTURE
    hdi = "/usr/bin/hdiutil"
    attachment = None
    try:
        attachment = plistlib.loads(
            command(
                [hdi, "attach", "-readonly", "-nomount", "-plist",
                 "-imagekey", "diskimage-class=CRawDiskImage", fixture]
            )
        )
        report["phase"] = "ATTEST"
        root = mac_attestation(attachment, plistlib.loads(command([hdi, "info", "-plist"])), fixture)
        raw = "/dev/r" + Path(root).name
        check(stat.S_ISCHR(os.stat(raw, follow_symlinks=False).st_mode), "not a raw node")
        settle(root + "s2")
        report["locator"] = raw
        report["phase"] = "ROUTE"
        report["route"] = run(
            sys.platform,
            lambda s: s.locator == raw,
            lambda s: s.locator == raw + "s2",
            fixture,
            markers,
            directory.parent,
        )
        report["phase"] = "UNPRIVILEGED"
        user = os.environ.get("SUDO_USER")
        check(bool(user) and user != "root", "no unprivileged user to test with")
        report["unprivileged"] = unprivileged(user, raw)
    finally:
        if attachment is not None:
            def cleanup() -> None:
                info = plistlib.loads(command([hdi, "info", "-plist"]))
                command([hdi, "detach", mac_attestation(attachment, info, fixture)])

            finish(cleanup, report)


def windows(directory: Path, markers: dict, report: dict) -> None:
    fixture = directory / FIXTURE
    vhd = directory / "gpt-512.vhd"
    shell = shutil.which("powershell.exe") or shutil.which("pwsh")
    check(shell is not None, "PowerShell unavailable")
    script = directory.parent / "attach.ps1"
    script.write_text(PS, encoding="utf-8")
    args: list[object] = [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-File", script, "-Fixture", vhd, "-Mode"]
    try:
        attached = json.loads(command([*args, "attach"]).decode("utf-8-sig"))
        report["phase"] = "ATTEST"
        number = win_attestation(attached, vhd, markers_size(directory))
        name = f"PhysicalDrive{number}"
        report["locator"] = name
        report["phase"] = "ROUTE"
        report["route"] = run(
            sys.platform,
            lambda s: s.kind.value == "disk" and (s.label == name or s.label.startswith(name + " ")),
            lambda s: s.kind.value == "partition" and s.label.startswith(f"{name} partition 2"),
            fixture,
            markers,
            directory.parent,
        )
    finally:
        finish(lambda: command([*args, "detach"]), report)


def markers_size(directory: Path) -> int:
    return (directory / FIXTURE).stat().st_size


def unprivileged(user: str, locator: str) -> dict:
    """Same route as an ordinary user: listed, then refused at open."""
    route = Path(__file__).with_name("raw_route.py")
    out = command(["sudo", "-n", "-u", user, sys.executable, route, "refused", locator])
    return {"result": out.decode("utf-8", "replace").strip()[-300:]}


def main() -> None:
    check(len(sys.argv) == 1, "no fixture or device argument is accepted")
    check(os.environ.get("GITHUB_ACTIONS") == "true", "disposable runner required")
    temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="recoverpy-native-", dir=temp))
    directory = root / "fixtures"
    report: dict = {
        "phase": "CREATE",
        "os": sys.platform,
        "release": platform.release(),
        "arch": platform.machine(),
        "python": sys.version.split()[0],
        "pointer_bits": ctypes.sizeof(ctypes.c_void_p) * 8,
        "detached": False,
        "status": "FAIL",
    }
    mapping = None
    try:
        if hasattr(os, "geteuid"):
            report["euid"] = os.geteuid()
            check(os.geteuid() == 0, "raw qualification needs explicit sudo")
        else:
            report["admin"] = bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
            check(report["admin"], "raw qualification needs an elevated token")
        generator = Path(__file__).with_name("generate_native_fixture.py")
        mapping = json.loads(command([sys.executable, generator, directory]))
        markers = mapping[FIXTURE]["markers"]
        report["phase"] = "ATTACH"
        if sys.platform.startswith("linux"):
            linux(directory, markers, report)
        elif sys.platform == "darwin":
            macos(directory, markers, report)
        elif sys.platform == "win32":
            windows(directory, markers, report)
        else:
            raise RuntimeError("unsupported runner")
        check(report["detached"], "cleanup not confirmed")
        report["status"] = "PASS"
    except Exception as error:  # noqa: BLE001 - every failure goes to the report
        report["error_type"] = type(error).__name__
        report["error"] = str(error)[:512]
    finally:
        if mapping is not None:
            try:
                report["fixture_unchanged"] = all(
                    digest(directory / name) == entry["sha256"] for name, entry in mapping.items()
                )
            except Exception:  # noqa: BLE001 - an unreadable fixture is a failure
                report["fixture_unchanged"] = False
            if not report["fixture_unchanged"]:
                report["status"] = "FAIL"
        print(json.dumps(report, indent=2, default=str))
        with (temp / "recoverpy-native-report.json").open("x", encoding="utf-8") as f:
            json.dump(report, f, indent=2, default=str)
    if report["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
