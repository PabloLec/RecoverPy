"""Native raw qualification on a disposable GitHub-hosted runner (G2–G5).

    sudo python bench.py qualify        # Linux, macOS
    python bench.py qualify             # Windows, elevated runner token

`qualify` creates a fresh synthetic disk image (no device or image path is
ever accepted), attaches it read-only with the OS tool, attests that the
attached device is backed by that very file, runs the scenarios of
`scenarios.py` on it, then detaches the attested device. The fixture file
must be unchanged at the end. The OS tools are test tooling only: RecoverPy
itself never runs a command.

The report goes to stdout and to `$RUNNER_TEMP/recoverpy-native-report.json`.
"""

from __future__ import annotations

import argparse
import ast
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
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from attest import mac_attestation, path_match, win_attestation
from scenarios import (
    AttachedFixture,
    Fixture,
    check_image_route,
    check_refused,
    qualify_device,
    windows_disk,
    windows_partition,
)

HERE = Path(__file__).parent
FIXTURE_NAME = "gpt-512.img"
VHD_NAME = "gpt-512.vhd"
TOOL_TIMEOUT = 120


class BenchError(RuntimeError):
    """The bench itself could not attach, attest or detach the fixture."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise BenchError(message)


def tool(*args: object, timeout: int = TOOL_TIMEOUT, env: dict[str, str] | None = None) -> bytes:
    """Run a trusted OS tool; fail with a short, bounded diagnostic."""
    done = subprocess.run(
        [str(a) for a in args], check=False, capture_output=True, timeout=timeout, env=env
    )
    if done.returncode:
        detail = done.stderr.decode("utf-8", "replace").replace("\n", " ")[:384]
        raise BenchError(f"{Path(str(args[0])).name} exited with {done.returncode}: {detail}")
    return done.stdout


def wait_for_node(path: str) -> None:
    for _ in range(50):
        if os.path.exists(path):
            return
        time.sleep(0.1)
    raise BenchError(f"{path} did not appear")


def locator_is(locator: str):
    return lambda source: source.locator == locator


@dataclass(frozen=True)
class Attachment:
    locator: str
    target: AttachedFixture


# ---------------------------------------------------------------- Linux
def attest_loop(device: str, image: Path) -> None:
    require(re.fullmatch(r"/dev/loop[0-9]+", device) is not None, "unexpected loop name")
    sysfs = Path("/sys/class/block") / Path(device).name
    require(path_match((sysfs / "loop/backing_file").read_text().strip(), image), "loop backing")
    require((sysfs / "ro").read_text().strip() == "1", "loop is writable")
    require((sysfs / "loop/offset").read_text().strip() == "0", "loop offset")
    require((sysfs / "loop/sizelimit").read_text().strip() == "0", "loop size limit")
    require(stat.S_ISBLK(os.stat(device, follow_symlinks=False).st_mode), "not a block device")


@contextmanager
def attached_loop(fixture: Fixture) -> Iterator[Attachment]:
    device = tool(
        "losetup", "--find", "--show", "--read-only", "--partscan", "--sector-size", "512", fixture.path
    ).decode("ascii").strip()
    try:
        attest_loop(device, fixture.path)
        wait_for_node(device + "p2")
        yield Attachment(device, AttachedFixture(fixture, locator_is(device), locator_is(device + "p2")))
    finally:
        attest_loop(device, fixture.path)
        tool("losetup", "--detach", device)


# ---------------------------------------------------------------- macOS
HDIUTIL = "/usr/bin/hdiutil"


def attested_whole_disk(attachment: dict, image: Path) -> str:
    return mac_attestation(attachment, plistlib.loads(tool(HDIUTIL, "info", "-plist")), image)


@contextmanager
def attached_disk_image(fixture: Fixture) -> Iterator[Attachment]:
    attachment = plistlib.loads(
        tool(HDIUTIL, "attach", "-readonly", "-nomount", "-plist",
             "-imagekey", "diskimage-class=CRawDiskImage", fixture.path)
    )
    try:
        whole = attested_whole_disk(attachment, fixture.path)
        raw = "/dev/r" + Path(whole).name
        require(stat.S_ISCHR(os.stat(raw, follow_symlinks=False).st_mode), "not a raw node")
        wait_for_node(whole + "s2")
        yield Attachment(raw, AttachedFixture(fixture, locator_is(raw), locator_is(raw + "s2")))
    finally:
        tool(HDIUTIL, "detach", attested_whole_disk(attachment, fixture.path))


# -------------------------------------------------------------- Windows
VHD_SCRIPT = r"""param([string]$Image, [string]$Mode)
$ErrorActionPreference = 'Stop'
if ($Mode -eq 'attach') {
    Mount-DiskImage -ImagePath $Image -Access ReadOnly -NoDriveLetter | Out-Null
}
$found = @(Get-DiskImage -ImagePath $Image)
if ($found.Count -ne 1) { throw 'ambiguous disk image' }
if ($Mode -eq 'detach') {
    if ($found[0].Attached) { Dismount-DiskImage -ImagePath $Image | Out-Null }
    exit 0
}
$disks = @($found[0] | Get-Disk)
if ($disks.Count -ne 1) { throw 'ambiguous disk' }
$d = $disks[0]
[ordered]@{
  image_path=$found[0].ImagePath; attached=$found[0].Attached;
  is_boot=$d.IsBoot; is_system=$d.IsSystem; is_read_only=$d.IsReadOnly;
  size=$d.Size; disk_number=$d.Number; partition_style=[string]$d.PartitionStyle
} | ConvertTo-Json -Compress
"""


def powershell(work: Path, name: str, script: str, *args: object, timeout: int = TOOL_TIMEOUT) -> bytes:
    shell = shutil.which("powershell.exe") or shutil.which("pwsh")
    require(shell is not None, "PowerShell unavailable")
    path = work / name
    path.write_text(script, encoding="utf-8")
    # A PSModulePath inherited from PowerShell 7 breaks the 5.1 modules.
    env = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
    return tool(
        shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-File", path, *args, timeout=timeout, env=env
    )


@contextmanager
def attached_vhd(fixture: Fixture, work: Path) -> Iterator[Attachment]:
    vhd = fixture.path.with_name(VHD_NAME)
    reply = powershell(work, "vhd.ps1", VHD_SCRIPT, "-Image", vhd, "-Mode", "attach")
    try:
        number = win_attestation(json.loads(reply.decode("utf-8-sig")), vhd, len(fixture.data))
        yield Attachment(
            f"PhysicalDrive{number}",
            AttachedFixture(fixture, windows_disk(number), windows_partition(number, 2)),
        )
    finally:
        powershell(work, "vhd.ps1", VHD_SCRIPT, "-Image", vhd, "-Mode", "detach")


def attached(fixture: Fixture, work: Path):
    if sys.platform.startswith("linux"):
        return attached_loop(fixture)
    if sys.platform == "darwin":
        return attached_disk_image(fixture)
    if sys.platform == "win32":
        return attached_vhd(fixture, work)
    raise BenchError(f"unsupported platform {sys.platform}")


# ------------------------------------------------- unprivileged accounts
STANDARD_SCRIPT = r"""param([string]$Python, [string]$Bench, [string]$Disk, [string]$Report)
$ErrorActionPreference = 'Stop'
$secret = ConvertTo-SecureString $env:RECOVERPY_STANDARD_PASSWORD -AsPlainText -Force
$account = New-Object System.Management.Automation.PSCredential(".\$env:RECOVERPY_STANDARD_USER", $secret)
$child = Start-Process -FilePath $Python -ArgumentList @($Bench, 'standard', $Disk, $Report) `
    -Credential $account -LoadUserProfile -NoNewWindow -Wait -PassThru -WorkingDirectory $env:PUBLIC
exit $child.ExitCode
"""


def unprivileged_checks(attachment: Attachment, work: Path) -> dict[str, object]:
    """Run the ordinary-user scenarios in a process of another account."""
    if sys.platform == "win32":
        require(bool(os.environ.get("RECOVERPY_STANDARD_USER")), "no standard account provided")
        report = Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "recoverpy-standard.txt"
        report.unlink(missing_ok=True)
        number = attachment.locator.removeprefix("PhysicalDrive")
        powershell(work, "standard.ps1", STANDARD_SCRIPT,
                   "-Python", sys.executable, "-Bench", Path(__file__), "-Disk", number, "-Report", report,
                   timeout=600)
        result = ast.literal_eval(report.read_text(encoding="utf-8"))
        require(result.get("status") == "PASS", f"standard account: {result.get('error')}")
        return result
    user = os.environ.get("SUDO_USER")
    require(bool(user) and user != "root", "no ordinary account to run as")
    output = tool("sudo", "-n", "-u", user, sys.executable, Path(__file__), "refused", attachment.locator)
    return ast.literal_eval(output.decode("utf-8").strip().splitlines()[-1])


# ----------------------------------------------------------------- report
def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def environment() -> dict[str, object]:
    return {
        "os": sys.platform,
        "release": platform.release(),
        "arch": platform.machine(),
        "python": sys.version.split()[0],
        "pointer_bits": ctypes.sizeof(ctypes.c_void_p) * 8,
    }


def require_privileges() -> None:
    if hasattr(os, "geteuid"):
        require(os.geteuid() == 0, "run as root (sudo)")
    else:
        require(bool(ctypes.windll.shell32.IsUserAnAdmin()), "run with an elevated token")  # type: ignore[attr-defined]


def create_fixtures(work: Path) -> tuple[Fixture, dict[str, str]]:
    folder = work / "fixtures"
    manifest = json.loads(tool(sys.executable, HERE / "generate_native_fixture.py", folder))
    hashes = {name: entry["sha256"] for name, entry in manifest.items()}
    return Fixture(folder / FIXTURE_NAME, manifest[FIXTURE_NAME]["markers"]), hashes


def qualify() -> int:
    require(os.environ.get("GITHUB_ACTIONS") == "true", "only on a disposable CI runner")
    runner_temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    work = Path(tempfile.mkdtemp(prefix="recoverpy-native-", dir=runner_temp))
    report: dict[str, object] = {**environment(), "status": "FAIL"}
    try:
        require_privileges()
        fixture, hashes = create_fixtures(work)
        with attached(fixture, work) as attachment:
            report["locator"] = attachment.locator
            report["device"] = qualify_device(sys.platform, attachment.target, work)
            report["unprivileged"] = unprivileged_checks(attachment, work)
        report["detached"] = True
        report["fixtures_unchanged"] = all(digest(fixture.path.with_name(n)) == h for n, h in hashes.items())
        require(report["fixtures_unchanged"] is True, "a fixture file changed")
        report["status"] = "PASS"
    except Exception as error:  # noqa: BLE001 - every failure is reported
        report["error"] = f"{type(error).__name__}: {error}"[:512]
    print(json.dumps(report, indent=2))
    (runner_temp / "recoverpy-native-report.json").write_text(json.dumps(report, indent=2))
    return 0 if report["status"] == "PASS" else 1


# ------------------------------------------------- child process modes
def refused(locator: str) -> int:
    """POSIX child run as the ordinary account."""
    require(os.geteuid() != 0, "must not run as root")
    print(check_refused(sys.platform, locator_is(locator)))
    return 0


def standard(disk: int, report_path: Path) -> int:
    """Windows child run as the standard account."""
    from recoverpy.lib.platforms.windows import environment as windows

    report: dict[str, object] = {"status": "FAIL"}
    try:
        report["elevated"] = windows.is_elevated()
        require(report["elevated"] is False, "the token is elevated")
        with tempfile.TemporaryDirectory() as folder:
            report.update(check_image_route(sys.platform, Path(folder)))
        report.update(check_refused(sys.platform, windows_disk(disk)))
        report["status"] = "PASS"
    except Exception as error:  # noqa: BLE001 - reported to the elevated parent
        report["error"] = f"{type(error).__name__}: {error}"[:512]
    report_path.write_text(repr(report), encoding="utf-8")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("qualify")
    child = commands.add_parser("refused")
    child.add_argument("locator")
    child = commands.add_parser("standard")
    child.add_argument("disk", type=int)
    child.add_argument("report", type=Path)
    args = parser.parse_args()
    if args.command == "refused":
        return refused(args.locator)
    if args.command == "standard":
        return standard(args.disk, args.report)
    return qualify()


if __name__ == "__main__":
    raise SystemExit(main())
