"""Native raw qualification on a disposable GitHub-hosted runner (G2–G5).

    sudo python bench.py qualify        # Linux, macOS
    python bench.py qualify             # Windows, elevated runner token

`qualify` creates fresh synthetic disks (no device or image path is ever
accepted), attaches each read-only with the OS tool, attests that the
attached device is backed by that very file, runs the scenarios of
`scenarios.py` on it and detaches the attested device:

- a 64 MiB GPT disk, read whole as a disk and as a partition by the
  administrator, then refused to an ordinary account;
- a disk of more than 8 GiB, read across the 2**31 and 2**32 byte limits
  and up to its last sector (4096-byte sectors on Linux).

The fixture files must be unchanged at the end. The OS tools are test tooling only: RecoverPy itself never runs a
command.

The report goes to stdout and to `$RUNNER_TEMP/recoverpy-native-report.json`.
"""

from __future__ import annotations

import argparse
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
from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from attest import mac_attestation, path_match, win_attestation
from large_fixtures import Marker
from scenarios import (
    AttachedFixture,
    Fixture,
    LargeFixture,
    Match,
    check_refused,
    check_user_image,
    device_node,
    qualify_device,
    qualify_large_device,
    windows_partition,
)

HERE = Path(__file__).parent
FIXTURE_NAME = "gpt-512.img"
VHD_NAME = "gpt-512.vhd"
TOOL_TIMEOUT = 120
REPORT_NAME = "recoverpy-native-report.json"


class BenchError(RuntimeError):
    """The bench itself could not attach, attest or detach the fixture."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise BenchError(message)


def tool(*args: object, timeout: int = TOOL_TIMEOUT, env: dict[str, str] | None = None) -> bytes:
    """Run a trusted OS tool; fail with a short, bounded diagnostic."""
    done = subprocess.run(
        [str(arg) for arg in args], check=False, capture_output=True, timeout=timeout, env=env
    )
    if done.returncode:
        detail = done.stderr.decode("utf-8", "replace").replace("\n", " ")[:384]
        raise BenchError(f"{Path(str(args[0])).name} exited with {done.returncode}: {detail}")
    return done.stdout


def powershell(script: str, *args: object, timeout: int = TOOL_TIMEOUT) -> bytes:
    """Run one of the `windows/*.ps1` scripts with Windows PowerShell."""
    shell = shutil.which("powershell.exe")
    require(shell is not None, "Windows PowerShell unavailable")
    # A PSModulePath inherited from PowerShell 7 breaks the 5.1 modules.
    env = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
    command = (shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-File", HERE / "windows" / script)
    return tool(*command, *args, timeout=timeout, env=env)


def wait_for_node(path: str) -> None:
    for _ in range(50):
        if os.path.exists(path):
            return
        time.sleep(0.1)
    raise BenchError(f"{path} did not appear")


# ------------------------------------------------------------------- Linux
def attest_loop(device: str, image: Path) -> None:
    """`device` is a read-only loop device backed by `image`, whole."""
    require(re.fullmatch(r"/dev/loop[0-9]+", device) is not None, "unexpected loop name")
    sysfs = Path("/sys/class/block") / Path(device).name
    require(path_match((sysfs / "loop/backing_file").read_text().strip(), image), "loop backing")
    require((sysfs / "ro").read_text().strip() == "1", "loop is writable")
    require((sysfs / "loop/offset").read_text().strip() == "0", "loop offset")
    require((sysfs / "loop/sizelimit").read_text().strip() == "0", "loop size limit")
    require(stat.S_ISBLK(os.stat(device, follow_symlinks=False).st_mode), "not a block device")


@contextmanager
def attached_loop(image: Path, sector: int) -> Generator[str]:
    reply = tool("losetup", "--find", "--show", "--read-only", "--partscan",
                 "--sector-size", sector, image)
    device = reply.decode("ascii").strip()
    try:
        attest_loop(device, image)
        yield device
    finally:
        attest_loop(device, image)  # never detach a device we did not attach
        tool("losetup", "--detach", device)


# ------------------------------------------------------------------- macOS
HDIUTIL = "/usr/bin/hdiutil"


def attested_whole_disk(attachment: object, image: Path) -> str:
    """The `/dev/diskN` node `hdiutil info` associates with `image`."""
    return mac_attestation(attachment, plistlib.loads(tool(HDIUTIL, "info", "-plist")), image)


@contextmanager
def attached_disk_image(image: Path) -> Generator[str]:
    reply = tool(HDIUTIL, "attach", "-readonly", "-nomount", "-plist",
                 "-imagekey", "diskimage-class=CRawDiskImage", image)
    attachment = plistlib.loads(reply)
    try:
        raw = "/dev/r" + Path(attested_whole_disk(attachment, image)).name
        require(stat.S_ISCHR(os.stat(raw, follow_symlinks=False).st_mode), "not a raw node")
        yield raw
    finally:
        tool(HDIUTIL, "detach", attested_whole_disk(attachment, image))


# ----------------------------------------------------------------- Windows
@contextmanager
def attached_vhd(vhd: Path, size: int, partition_style: str) -> Generator[str]:
    reply = powershell("attach-vhd.ps1", "-Image", vhd)
    try:
        report = json.loads(reply.decode("utf-8-sig"))
        yield f"PhysicalDrive{win_attestation(report, vhd, size, partition_style)}"
    finally:
        powershell("detach-vhd.ps1", "-Image", vhd)


# ------------------------------------------------------------ per platform
@dataclass(frozen=True)
class DiskToAttach:
    """A fixture disk: the file the OS attaches and what the disk must be."""

    image: Path  # raw image on Linux and macOS
    vhd: Path  # the same disk as a VHD, for Windows
    size: int
    partitioned: bool
    linux_sector: int = 512


def attached(disk: DiskToAttach) -> AbstractContextManager[str]:
    """Attach `disk` read-only with the tool of this OS for the `with` block;
    yield its name as the device list shows it."""
    if sys.platform.startswith("linux"):
        return attached_loop(disk.image, disk.linux_sector)
    if sys.platform == "darwin":
        return attached_disk_image(disk.image)
    if sys.platform == "win32":
        return attached_vhd(disk.vhd, disk.size, "GPT" if disk.partitioned else "RAW")
    raise BenchError(f"unsupported platform {sys.platform}")


def second_partition(disk_name: str) -> Match:
    """The raw partition of the GPT fixture, once the OS has listed it."""
    if sys.platform == "win32":
        return windows_partition(disk_name, 2)
    node = disk_name + ("p2" if sys.platform.startswith("linux") else "s2")
    wait_for_node(node)
    return device_node(node)


# ---------------------------------------------------------- ordinary account
def as_ordinary_user(disk_name: str) -> dict[str, object]:
    """Run `bench.py ordinary-user` in a process of a non-administrator."""
    if sys.platform == "win32":
        return as_windows_standard_account(disk_name)
    user = os.environ.get("SUDO_USER")
    require(bool(user) and user != "root", "no ordinary account to run as")
    output = tool("sudo", "-n", "-u", user, sys.executable, Path(__file__), "ordinary-user", disk_name)
    return json.loads(output.splitlines()[-1])


def as_windows_standard_account(disk_name: str) -> dict[str, object]:
    """Secondary Logon cannot hand the output back: the child writes a report
    file in the public folder, readable by both accounts."""
    require(bool(os.environ.get("RECOVERPY_STANDARD_USER")), "no standard account provided")
    report = Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "recoverpy-standard.json"
    report.unlink(missing_ok=True)
    powershell("run-as-standard.ps1", "-Python", sys.executable, "-Bench", Path(__file__),
               "-Disk", disk_name, "-Report", report, timeout=600)
    return json.loads(report.read_text(encoding="utf-8"))


def ordinary_user(disk_name: str, report_path: Path | None) -> int:
    """Child mode: what a non-administrator can and cannot do."""
    from recoverpy.bootstrap import environment_advice

    report: dict[str, object] = {"status": "FAIL"}
    try:
        report["elevated"] = environment_advice().elevated
        require(report["elevated"] is False, "the process is elevated")
        with tempfile.TemporaryDirectory() as folder:
            report.update(check_user_image(sys.platform, Path(folder)))
        report.update(check_refused(sys.platform, disk_name))
        report["status"] = "PASS"
    except Exception as error:  # noqa: BLE001 - reported to the administrator parent
        report["error"] = f"{type(error).__name__}: {error}"[:512]
    text = json.dumps(report)
    if report_path is not None:
        report_path.write_text(text, encoding="utf-8")
    print(text)
    return 0


# -------------------------------------------------------------- qualification
def require_privileges() -> None:
    if sys.platform == "win32":
        require(bool(ctypes.windll.shell32.IsUserAnAdmin()), "run with an elevated token")
    else:
        require(os.geteuid() == 0, "run as root (sudo)")


def environment() -> dict[str, object]:
    return {
        "os": sys.platform,
        "release": platform.release(),
        "arch": platform.machine(),
        "python": sys.version.split()[0],
        "pointer_bits": ctypes.sizeof(ctypes.c_void_p) * 8,
    }


def digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def unchanged(digests: dict[Path, str]) -> bool:
    return all(digest(path) == value for path, value in digests.items())


def create_fixture(work: Path) -> tuple[DiskToAttach, Fixture, dict[Path, str]]:
    """The 64 MiB GPT disk, as an image and a VHD, and every file's digest."""
    folder = work / "fixtures"
    manifest = json.loads(tool(sys.executable, HERE / "generate_native_fixture.py", folder))
    digests = {folder / name: entry["sha256"] for name, entry in manifest.items()}
    fixture = Fixture(folder / FIXTURE_NAME, manifest[FIXTURE_NAME]["markers"])
    disk = DiskToAttach(fixture.path, folder / VHD_NAME, fixture.size, partitioned=True)
    return disk, fixture, digests


def create_large_fixture(work: Path) -> tuple[DiskToAttach, LargeFixture]:
    """A disk of more than 8 GiB: a sparse raw image, or a dynamic VHD on Windows."""
    kind = "vhd" if sys.platform == "win32" else "sparse"
    manifest = json.loads(tool(sys.executable, HERE / "large_fixtures.py", kind, work / "large"))
    path, size = Path(manifest["path"]), manifest["size"]
    markers = tuple(Marker(offset, bytes.fromhex(data)) for offset, data in manifest["markers"])
    # 4096-byte logical sectors on Linux, to cover a geometry other than 512.
    disk = DiskToAttach(path, path, size, partitioned=False, linux_sector=4096)
    return disk, LargeFixture(path, size, markers)


def logical_sector(disk: DiskToAttach) -> int:
    return disk.linux_sector if sys.platform.startswith("linux") else 512


def qualify_attached_fixture(work: Path) -> dict[str, object]:
    """The GPT fixture: whole disk and partition as the administrator, then
    what an ordinary account may do."""
    disk, fixture, digests = create_fixture(work)
    with attached(disk) as disk_name:
        target = AttachedFixture(fixture, disk_name, second_partition(disk_name))
        administrator = qualify_device(sys.platform, target, work)
        ordinary = as_ordinary_user(disk_name)
    require(ordinary.get("status") == "PASS", f"ordinary user: {ordinary.get('error')}")
    require(unchanged(digests), "a fixture file changed")
    return {
        "disk": disk_name,
        "administrator": administrator,
        "ordinary_user": ordinary,
        "detached": True,
        "fixtures_unchanged": True,
    }


def qualify_large_fixture(work: Path) -> dict[str, object]:
    """Offsets beyond 2**32 on a disk of more than 8 GiB."""
    disk, fixture = create_large_fixture(work)
    digests = {disk.image: digest(disk.image)}
    with attached(disk) as disk_name:
        report = qualify_large_device(
            sys.platform, disk_name, fixture, logical_sector(disk), work
        )
    require(unchanged(digests), "the large fixture changed")
    return {"disk": disk_name, **report, "detached": True, "fixture_unchanged": True}


def qualify() -> int:
    require(os.environ.get("GITHUB_ACTIONS") == "true", "only on a disposable CI runner")
    runner_temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    work = Path(tempfile.mkdtemp(prefix="recoverpy-native-", dir=runner_temp))
    report: dict[str, object] = environment()
    try:
        require_privileges()
        report.update(qualify_attached_fixture(work))
        report["large_disk"] = qualify_large_fixture(work)
        report["status"] = "PASS"
    except Exception as error:  # noqa: BLE001 - every failure is reported
        report["status"] = "FAIL"
        report["error"] = f"{type(error).__name__}: {error}"[:512]
    text = json.dumps(report, indent=2)
    print(text)
    (runner_temp / REPORT_NAME).write_text(text)
    return 0 if report["status"] == "PASS" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Native raw qualification on a CI runner.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("qualify", help="attach, qualify and detach a fresh fixture")
    child = commands.add_parser("ordinary-user", help="child process of `qualify`")
    child.add_argument("disk", help="the attached fixture disk, as the bench names it")
    child.add_argument("--report", type=Path, help="also write the JSON report there")
    args = parser.parse_args()
    if args.command == "ordinary-user":
        return ordinary_user(args.disk, args.report)
    return qualify()


if __name__ == "__main__":
    raise SystemExit(main())
