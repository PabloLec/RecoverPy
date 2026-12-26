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
  and up to its last sector (4096-byte sectors on Linux);
- a fresh disk formatted with this OS's filesystem (ext4, NTFS, APFS),
  mounted writable on a private folder only long enough to write, delete
  and replace files through the file API (`filesystems.py`), then searched
  read-only against an oracle of its bytes; before that, a descriptor of a
  detached disk must not open the disk attached in its place;
- on Linux, a device-mapper device made of `zero` and `error` targets only,
  whose bad range must fail reads and end a search FAILED;
- on Linux, real LVM, LUKS and Btrfs storage over two fresh disks
  (`linux_storage.py`).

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
import secrets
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

sys.path.insert(0, str(Path(__file__).parents[1]))  # driver.py
sys.path.insert(0, str(Path(__file__).parent))

from attest import mac_attestation, path_match, win_attestation
from driver import AppDriver
from filesystems import FS_SIZE, Markers, seed_and_transition
from large_fixtures import Marker
from scenarios import (
    AttachedFixture,
    Fixture,
    LargeFixture,
    Match,
    check_filesystem_disk,
    check_read_error,
    check_refused,
    check_stale_descriptor,
    check_user_image,
    device_node,
    fixture_disk,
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


def tool(
    *args: object,
    timeout: int = TOOL_TIMEOUT,
    env: dict[str, str] | None = None,
    stdin: bytes | None = None,
) -> bytes:
    """Run a trusted OS tool; fail with a short, bounded diagnostic."""
    done = subprocess.run(
        [str(arg) for arg in args], check=False, capture_output=True, timeout=timeout, env=env,
        input=stdin,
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
def attest_loop(device: str, image: Path, *, writable: bool = False) -> None:
    """`device` is a loop device backed by `image`, whole, read-only unless
    `writable` (only the filesystem preparation attaches one writable)."""
    require(re.fullmatch(r"/dev/loop[0-9]+", device) is not None, "unexpected loop name")
    sysfs = Path("/sys/class/block") / Path(device).name
    require(path_match((sysfs / "loop/backing_file").read_text().strip(), image), "loop backing")
    require((sysfs / "ro").read_text().strip() == ("0" if writable else "1"), "loop access mode")
    require((sysfs / "loop/offset").read_text().strip() == "0", "loop offset")
    require((sysfs / "loop/sizelimit").read_text().strip() == "0", "loop size limit")
    require(stat.S_ISBLK(os.stat(device, follow_symlinks=False).st_mode), "not a block device")


def wait_loop_free(device: str) -> None:
    """A detach can complete later (udev may still hold the device open)."""
    require(re.fullmatch(r"/dev/loop[0-9]+", device) is not None, "unexpected loop name")
    backing = Path("/sys/class/block") / Path(device).name / "loop" / "backing_file"
    for _ in range(100):
        if not backing.exists():
            return
        time.sleep(0.1)
    raise BenchError(f"{device} still bound after its detach")


@contextmanager
def attached_loop(image: Path, sector: int, node: str | None = None) -> Generator[str]:
    """Attach `image` on the first free loop device, or on `node` once free."""
    if node is not None:
        wait_loop_free(node)
    options = ("--show", "--read-only", "--partscan", "--sector-size", sector)
    where = (node,) if node is not None else ("--find",)
    reply = tool("losetup", *options, *where, image)
    device = reply.decode("ascii").strip() if node is None else node
    try:
        attest_loop(device, image)
        yield device
    finally:
        attest_loop(device, image)  # never detach a device we did not attach
        tool("losetup", "--detach", device)


@contextmanager
def writable_loop(image: Path) -> Generator[str]:
    """Attach writable a fresh file created by the bench."""
    device = tool("losetup", "--find", "--show", image).decode("ascii").strip()
    try:
        attest_loop(device, image, writable=True)
        yield device
    finally:
        attest_loop(device, image, writable=True)
        tool("losetup", "--detach", device)


# ------------------------------------------------------------------- macOS
HDIUTIL = "/usr/bin/hdiutil"


def apfs_containers() -> dict[str, list[str]]:
    """Every APFS container disk and its physical stores, as `/dev` nodes."""
    listing = plistlib.loads(tool("/usr/sbin/diskutil", "apfs", "list", "-plist"))
    return {
        f"/dev/{container['ContainerReference']}": [
            f"/dev/{store['DeviceIdentifier']}" for store in container.get("PhysicalStores", [])
        ]
        for container in listing.get("Containers", [])
    }


def attested_whole_disk(attachment: object, image: Path) -> str:
    """The `/dev/diskN` node `hdiutil info` associates with `image`."""
    info = plistlib.loads(tool(HDIUTIL, "info", "-plist"))
    return mac_attestation(attachment, info, image, apfs_containers())


def detach_disk_image(attachment: object, image: Path) -> None:
    """Unmount then detach the attested disk of `image`. Spotlight or
    fseventsd may still hold a volume just written: retry, then force (the
    disk is the bench's own fixture, attested again before each attempt)."""
    for attempt in range(6):
        disk = attested_whole_disk(attachment, image)
        if attempt == 0:
            subprocess.run(["/usr/sbin/diskutil", "unmountDisk", disk], check=False,
                           capture_output=True, timeout=TOOL_TIMEOUT)
        force = ("-force",) if attempt == 5 else ()
        try:
            tool(HDIUTIL, "detach", *force, disk)
            return
        except BenchError:
            if attempt == 5:
                raise
            time.sleep(2)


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
        detach_disk_image(attachment, image)


# ----------------------------------------------------------------- Windows
@contextmanager
def attached_vhd(vhd: Path, size: int, partition_style: str) -> Generator[str]:
    reply = powershell("attach-vhd.ps1", "-Image", vhd)
    try:
        report = json.loads(reply.decode("utf-8-sig"))
        yield f"PhysicalDrive{win_attestation(report, vhd, size, partition_style)}"
    finally:
        powershell("detach-vhd.ps1", "-Image", vhd)


# ------------------------------------------------- filesystem preparation
# Only these functions attach a fixture writable: a fresh file created by the
# bench, attested before formatting, mounted on a private empty folder.
def _attested_mount(mount: Path, device: str) -> None:
    assert sys.platform != "win32"  # the NTFS script attests its own access path
    require(os.stat(mount).st_dev == os.stat(device).st_rdev, "mount is not the fixture")


def ext4_filesystem(image: Path, mount: Path, markers: Markers) -> dict[str, bool]:
    tool("mkfs.ext4", "-q", "-F", "-L", "RPYFS", image)  # on the regular file itself
    with writable_loop(image) as device:
        tool("mount", "-t", "ext4", device, mount)
        try:
            _attested_mount(mount, device)
            # The destination proof reads the journal location from jbd2.
            assert sys.platform.startswith("linux")
            from recoverpy.lib.platforms.linux.proof import internal_journal

            require(internal_journal(Path("/proc"), Path(device).name),
                    "jbd2 does not list the internal journal of the fixture")
            return seed_and_transition(mount, markers)
        finally:
            tool("umount", mount)


def _apfs_volume(disk: str) -> str:
    """The single APFS volume whose container lives on `disk` (by IOMedia
    identifiers from diskutil, never by guessing a name)."""
    listing = plistlib.loads(tool("/usr/sbin/diskutil", "apfs", "list", "-plist"))
    prefix = Path(disk).name + "s"
    found = [
        volume["DeviceIdentifier"]
        for container in listing.get("Containers", [])
        if any(str(store.get("DeviceIdentifier", "")).startswith(prefix)
               for store in container.get("PhysicalStores", []))
        for volume in container.get("Volumes", [])
    ]
    require(len(found) == 1, f"{len(found)} APFS volumes on the fixture")
    return str(found[0])


def apfs_filesystem(image: Path, markers: Markers) -> dict[str, bool]:
    reply = tool(HDIUTIL, "attach", "-nomount", "-plist",
                 "-imagekey", "diskimage-class=CRawDiskImage", image)
    attachment = plistlib.loads(reply)
    disk = attested_whole_disk(attachment, image)
    try:
        tool("/usr/sbin/diskutil", "eraseDisk", "APFS", "RPYFS", "GPT", disk)
        volume = _apfs_volume(disk)
        info = plistlib.loads(tool("/usr/sbin/diskutil", "info", "-plist", volume))
        mount = Path(str(info.get("MountPoint", "")))
        require(mount.is_absolute() and mount != Path("/"), "APFS volume not mounted")
        _attested_mount(mount, f"/dev/{volume}")
        return seed_and_transition(mount, markers)
    finally:
        detach_disk_image(attachment, image)


def ntfs_filesystem(vhd: Path, size: int, mount: Path, markers: Markers) -> dict[str, bool]:
    reply = powershell("prepare-ntfs.ps1", "-Image", vhd, "-AccessPath", mount, timeout=300)
    try:
        report = json.loads(reply.decode("utf-8-sig"))
        win_attestation(report, vhd, size, "GPT", read_only=False)
        require(report.get("file_system") == "NTFS", "partition not formatted NTFS")
        return seed_and_transition(mount, markers)
    finally:
        powershell("release-ntfs.ps1", "-Image", vhd, "-AccessPath", mount)


def create_filesystem_disk(work: Path, markers: Markers) -> tuple[DiskToAttach, dict[str, bool]]:
    """A fresh disk of this OS's filesystem where files were written,
    deleted and replaced; detached when this returns."""
    folder = work / "filesystem"
    mount = folder / "mount"
    mount.mkdir(parents=True)
    if sys.platform == "win32":
        manifest = json.loads(tool(sys.executable, HERE / "generate_native_fixture.py", folder / "vhd"))
        vhd = folder / "vhd" / VHD_NAME
        size = int(manifest[FIXTURE_NAME]["bytes"])
        proof = ntfs_filesystem(vhd, size, mount, markers)
        return DiskToAttach(vhd, vhd, size, partitioned=True), proof
    image = folder / "filesystem.img"
    with image.open("xb") as handle:
        handle.truncate(FS_SIZE)
    if sys.platform == "darwin":
        proof = apfs_filesystem(image, markers)
    else:
        proof = ext4_filesystem(image, mount, markers)
    return DiskToAttach(image, image, FS_SIZE, partitioned=sys.platform == "darwin"), proof


def disk_bytes(disk: DiskToAttach) -> bytes:
    """What the detached disk holds: the raw image, or the payload of the
    fixed VHD (its footer excluded)."""
    with (disk.vhd if sys.platform == "win32" else disk.image).open("rb") as handle:
        data = handle.read(disk.size)
    require(len(data) == disk.size, "short disk file")
    return data


# --------------------------------------------------------- Linux read error
def dm_table(error_start: int, error_sectors: int, total: int = 384) -> bytes:
    """`zero` sectors around one `error` range (512-byte sectors)."""
    end = error_start + error_sectors
    return (f"0 {error_start} zero\n{error_start} {error_sectors} error\n"
            f"{end} {total - end} zero\n").encode("ascii")


# A wide unreadable range (64 KiB): a search stops, and skipping it exceeds
# the isolation bound. A narrow one (4 KiB): it is skipped and reported.
DM_WIDE = (128, 128)
DM_NARROW = (128, 8)


@contextmanager
def read_error_device(table: bytes) -> Generator[str]:
    """A new read-only device-mapper device made only of `zero` and `error`
    targets: no backing disk at all. Removed by its own name and UUID only."""
    if not Path("/sys/module/dm_mod").exists():
        tool("modprobe", "dm_mod")
    token = secrets.token_hex(6)
    name, uuid = f"recoverpy-error-{token}", f"RECOVERPY-ERROR-{token}"
    tool("dmsetup", "create", name, "--uuid", uuid, "--readonly", "--readahead", "none",
         stdin=table)
    try:
        node = os.path.realpath(f"/dev/mapper/{name}")
        sysfs = Path("/sys/class/block") / Path(node).name
        require((sysfs / "dm/uuid").read_text().strip() == uuid, "device-mapper UUID")
        require((sysfs / "ro").read_text().strip() == "1", "device-mapper device is writable")
        require(not any((sysfs / "slaves").iterdir()), "device-mapper device has a backing disk")
        require(tool("dmsetup", "table", name).decode().split() == table.decode().split(),
                "device-mapper table")
        yield name
    finally:
        tool("dmsetup", "remove", name)


def qualify_read_error() -> dict[str, object]:
    if not sys.platform.startswith("linux"):
        return {"status": "not applicable: device-mapper is Linux only"}
    report: dict[str, object] = {}
    for key, (start, sectors) in (("wide", DM_WIDE), ("narrow", DM_NARROW)):
        with read_error_device(dm_table(start, sectors)) as name:
            report[key] = check_read_error(sys.platform, f"mapper/{name}", start * 512,
                                           (start + sectors) * 512, wide=key == "wide")
    return report


@contextmanager
def two_disks(work: Path, name: str) -> Generator[tuple[str, str]]:
    """Two fresh 128 MiB disks, attached writable."""
    images = [work / f"{name}-{index}.img" for index in (1, 2)]
    for image in images:
        with image.open("xb") as handle:
            handle.truncate(128 << 20)
    with writable_loop(images[0]) as first, writable_loop(images[1]) as second:
        yield first, second


def qualify_linux_storage(work: Path) -> dict[str, object]:
    if not sys.platform.startswith("linux"):
        return {"status": "not applicable: LVM, dm-crypt and Btrfs are Linux only"}
    from linux_storage import check_btrfs, check_mapped_volumes

    with two_disks(work, "mapped") as (first, second):
        mapped = check_mapped_volumes(tool, first, second)
    mount = work / "btrfs"
    mount.mkdir(mode=0o700)
    with two_disks(work, "btrfs") as (first, second):
        return {"mapped": mapped, "btrfs": check_btrfs(tool, first, second, mount)}


# ------------------------------------------------------------ per platform
@dataclass(frozen=True)
class DiskToAttach:
    """A fixture disk: the file the OS attaches and what the disk must be."""

    image: Path  # raw image on Linux and macOS
    vhd: Path  # the same disk as a VHD, for Windows
    size: int
    partitioned: bool
    linux_sector: int = 512


def attached(disk: DiskToAttach, reuse: str | None = None) -> AbstractContextManager[str]:
    """Attach `disk` read-only with the tool of this OS for the `with` block;
    yield its name as the device list shows it. On Linux, `reuse` names the
    loop device to attach it to (the others pick the name themselves)."""
    if sys.platform.startswith("linux"):
        return attached_loop(disk.image, disk.linux_sector, reuse)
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


def check_virtual_disk_host(disk_name: str, image: Path) -> str:
    """The product finds the volume holding the VHD attached as `disk_name`,
    compared with the volume of the file itself, read from its own handle."""
    if sys.platform != "win32":
        return "not applicable: Windows virtual disks only"
    from recoverpy.lib.platforms.windows import dependency, inventory, wire
    from recoverpy.lib.platforms.windows.api import (
        FILE_READ_ATTRIBUTES,
        SHARE_ALL,
        NativeError,
    )
    from recoverpy.lib.platforms.windows.proof import volume_of
    from recoverpy.lib.platforms.windows.win32 import Win32

    api = Win32()
    number = int(disk_name.removeprefix("PhysicalDrive"))
    file = api.open(str(image), FILE_READ_ATTRIBUTES, SHARE_ALL)
    try:
        expected = volume_of(api, file)
    finally:
        api.close(file)
    with inventory.handle(api, inventory.physical_drive(number)) as opened:
        try:
            found = dependency.host_volumes(api, opened, number)
        except NativeError as error:
            return f"NOT RUN: {error}"
        except wire.Malformed as error:
            # What Windows really answers is the only useful clue.
            rows = dependency.parse(*api.storage_dependency(opened, wire.CAP))
            raise BenchError(f"host volume of the VHD: {error}: {rows!a}") from None
    require(found == (expected,), f"{len(found)} host volumes, not the one of the file")
    return "found"


def qualify_attached_fixture(work: Path) -> dict[str, object]:
    """The GPT fixture: whole disk and partition as the administrator, then
    what an ordinary account may do."""
    disk, fixture, digests = create_fixture(work)
    with attached(disk) as disk_name:
        target = AttachedFixture(fixture, disk_name, second_partition(disk_name))
        virtual_disk_host = check_virtual_disk_host(disk_name, disk.vhd)
        administrator = qualify_device(sys.platform, target, work)
        ordinary = as_ordinary_user(disk_name)
    require(ordinary.get("status") == "PASS", f"ordinary user: {ordinary.get('error')}")
    require(unchanged(digests), "a fixture file changed")
    return {
        "disk": disk_name,
        "virtual_disk_host": virtual_disk_host,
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


def qualify_filesystem(work: Path) -> dict[str, object]:
    """Deleted and replaced files on this OS's filesystem; on the way, a
    descriptor of a detached disk must not open the disk attached after it."""
    markers = Markers.unique()
    disk, logical = create_filesystem_disk(work, markers)
    data = disk_bytes(disk)
    (work / "stale").mkdir()
    stale_disk, _fixture, _digests = create_fixture(work / "stale")
    with AppDriver.for_platform(sys.platform) as app:
        with attached(stale_disk) as stale_name:
            stale = app.source(fixture_disk(stale_name), "fixture disk")
        # On Linux the new disk takes the very node of the old one: same
        # name and device number, new incarnation (reference §30.7).
        reuse = stale_name if sys.platform.startswith("linux") else None
        with attached(disk, reuse) as disk_name:
            refused = check_stale_descriptor(app, stale)
            report = check_filesystem_disk(sys.platform, disk_name, data, markers)
    require(disk_bytes(disk) == data, "the filesystem disk changed while read-only")
    return {"disk": disk_name, "logical": logical, "stale_descriptor": refused, **report}


def qualify() -> int:
    require(os.environ.get("GITHUB_ACTIONS") == "true", "only on a disposable CI runner")
    runner_temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    work = Path(tempfile.mkdtemp(prefix="recoverpy-native-", dir=runner_temp))
    report: dict[str, object] = environment()
    try:
        require_privileges()
        report.update(qualify_attached_fixture(work))
        report["large_disk"] = qualify_large_fixture(work)
        report["filesystem"] = qualify_filesystem(work)
        report["read_error"] = qualify_read_error()
        report["linux_storage"] = qualify_linux_storage(work)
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
