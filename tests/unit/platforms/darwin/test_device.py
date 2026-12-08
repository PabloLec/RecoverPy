"""macOS raw backend over the fake registry and a file posing as /dev/rdiskN.

No device node is opened: `lstat`, `fstat`, `open` and the ioctls are
injected so an ordinary temporary file stands for the raw node; reads still
go through `os.pread` on that file.
"""

from __future__ import annotations

import errno
import os
import stat
import struct
import sys
from types import SimpleNamespace

import pytest

from recoverpy.lib.platforms.darwin import wire
from recoverpy.lib.platforms.darwin.api import Entry
from recoverpy.lib.platforms.darwin.device import DarwinRawBackend, layers
from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.storage.models import AccessState, MountState, SourceKind
from recoverpy.lib.storage.service import StorageService

from .fakes import MIB, FakeNative

RDEV = 0x01000004


class FakeNodes:
    """Raw nodes: every /dev/rdiskN exists; one is backed by a real file."""

    def __init__(self, tmp_path, data: bytes, *, block=512):
        self.image = tmp_path / "backing.img"
        self.image.write_bytes(data)
        self.size = len(data)
        self.block = block
        self.rdev = {f"/dev/rdisk{n}": RDEV + i for i, n in enumerate(
            ["0", "0s2", "3", "3s5", "4", "4s1", "5", "6", "6s1"])}
        self.handle_rdev: int | None = None
        self.mode = stat.S_IFCHR
        self.fail: dict[int, int] = {}
        self.opened: list[tuple[str, int]] = []
        self.open_error: int | None = None

    def lstat(self, path):
        if path not in self.rdev:
            raise FileNotFoundError(errno.ENOENT, "missing")
        return SimpleNamespace(st_mode=self.mode | 0o640, st_rdev=self.rdev[path])

    def open_device(self, path, flags):
        assert flags & (os.O_WRONLY | os.O_RDWR) == 0  # read-only, always
        assert flags & os.O_NOFOLLOW
        if self.open_error is not None:
            raise OSError(self.open_error, "open")
        fd = os.open(self.image, os.O_RDONLY)
        self.opened.append((path, fd))
        return fd

    def fstat(self, fd):
        os.fstat(fd)  # a closed fd still fails like the real call
        path = self.opened[-1][0]
        rdev = self.handle_rdev if self.handle_rdev is not None else self.rdev[path]
        return SimpleNamespace(st_mode=stat.S_IFCHR | 0o640, st_rdev=rdev)

    def ioctl(self, fd, request, buffer, mutate):
        assert mutate is True and request in wire.CONTROL_CODES
        if request in self.fail:
            raise OSError(self.fail[request], "ioctl")
        values = {
            wire.DKIOCGETBLOCKSIZE: struct.pack("=I", self.block),
            wire.DKIOCGETBLOCKCOUNT: struct.pack("=Q", self.size // self.block),
            wire.DKIOCGETPHYSICALBLOCKSIZE: struct.pack("=I", 4096),
        }
        buffer[:] = values[request]
        return 0


@pytest.fixture
def setup(tmp_path):
    native = FakeNative.mac()
    data = bytes(range(256)) * (8 * MIB // 256)
    nodes = FakeNodes(tmp_path, data)
    backend = DarwinRawBackend(
        lambda: native,
        open_device=nodes.open_device,
        fstat=nodes.fstat,
        lstat=nodes.lstat,
        access=lambda path, mode: path.endswith("disk4s1"),
        ioctl=nodes.ioctl,
    )
    return native, nodes, backend, data


def _by_name(report):
    return {s.locator.removeprefix("/dev/r"): s for s in report.sources}


def test_discovery_derives_kinds_from_providers_not_names(setup):
    _native, _nodes, backend, _data = setup
    report = backend.discover(1)
    assert report.complete and not report.errors
    found = _by_name(report)
    kinds = {name: s.kind for name, s in found.items()}
    assert kinds == {
        "disk0": SourceKind.PHYSICAL_DISK,
        "disk0s2": SourceKind.PARTITION,
        "disk3": SourceKind.LOGICAL_VOLUME,  # synthesized APFS container
        "disk3s5": SourceKind.LOGICAL_VOLUME,
        "disk4": SourceKind.PHYSICAL_DISK,
        "disk4s1": SourceKind.PARTITION,
        "disk5": SourceKind.LOGICAL_VOLUME,  # disk image
        "disk6": SourceKind.PHYSICAL_DISK,
        "disk6s1": SourceKind.PARTITION,
    }
    stick = found["disk4s1"]
    assert stick.mount_state is MountState.MOUNTED and stick.mount_points == ("/Volumes/STICK",)
    assert stick.filesystem == "msdos" and stick.access is AccessState.AVAILABLE
    assert stick.label == "disk4s1 (DOS_FAT_32)" and stick.size_hint == 8 * MIB
    assert found["disk0s2"].label == "disk0s2"  # GUID type codes are not labels
    assert found["disk0"].mount_state is MountState.UNMOUNTED
    assert found["disk0"].access is AccessState.DENIED
    assert all(s.backend == "darwin-raw" for s in report.sources)


def test_discovery_degrades_without_inventing(setup):
    native, nodes, backend, _data = setup
    native.stable = False
    native.fail.add("mounts")
    del nodes.rdev["/dev/rdisk5"]  # media published before its node
    report = backend.discover(2)
    assert not report.complete and len(report.errors) == 2
    found = _by_name(report)
    assert "disk5" not in found
    assert all(s.mount_state is MountState.UNKNOWN for s in found.values())
    native.fail.add("ancestry")
    found = _by_name(backend.discover(3))
    assert {s.kind for s in found.values()} == {SourceKind.UNKNOWN_DEVICE}
    native.fail.add("media")
    report = backend.discover(4)
    assert report.sources == () and not report.complete


def test_incomplete_provider_walk_is_never_a_physical_disk(setup):
    native, _nodes, backend, _data = setup
    native.entries[21] = Entry(21, "IOBlockStorageDriver", False, None, (20,), False)
    assert _by_name(backend.discover(1))["disk4"].kind is SourceKind.UNKNOWN_DEVICE
    assert not layers(native.ancestry((999,)), 999).complete


def test_open_reads_through_the_session_and_freezes_geometry(setup):
    _native, nodes, backend, data = setup
    descriptor = _by_name(backend.discover(1))["disk4"]
    service = StorageService({backend.name: backend})
    source = service.open(descriptor)
    try:
        info = source.info
        assert info.kind is SourceKind.PHYSICAL_DISK and info.raw
        assert info.size == len(data) and info.view.alignment == 512
        assert (info.logical_sector_size, info.physical_sector_size) == (512, 4096)
        assert info.baseline.identity == (200, nodes.rdev["/dev/rdisk4"])
        assert source.read_exact(1000, 600) == data[1000:1600]
        assert source.check_health().value == "valid"
        nodes.handle_rdev = 1234  # the node under the handle changed
        assert source.check_health().value != "valid"
    finally:
        source.request_close()
        source.finish_close()
    assert nodes.opened[0][0] == "/dev/rdisk4"


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        ("node_rdev", ErrorKind.DEVICE_CHANGED),
        ("handle_rdev", ErrorKind.DEVICE_CHANGED),
        ("block_node", ErrorKind.UNSUPPORTED_SOURCE),
        ("replugged", ErrorKind.DEVICE_CHANGED),
        ("removed", ErrorKind.DEVICE_CHANGED),
        ("registry_down", ErrorKind.PROOF_LOST),
        ("size", ErrorKind.DEVICE_CHANGED),
        ("block_size", ErrorKind.INVALID_GEOMETRY),
        ("no_geometry", ErrorKind.UNSUPPORTED_SOURCE),
        ("denied", ErrorKind.ACCESS_DENIED),
        ("not_permitted", ErrorKind.ACCESS_DENIED),
    ],
)
def test_open_refuses_another_device_or_unusable_geometry(setup, change, kind):
    native, nodes, backend, _data = setup
    descriptor = _by_name(backend.discover(1))["disk4"]
    if change == "node_rdev":
        nodes.rdev["/dev/rdisk4"] += 100
    elif change == "handle_rdev":
        nodes.handle_rdev = 77
    elif change == "block_node":
        nodes.mode = stat.S_IFBLK
    elif change == "replugged":
        native.replug("disk4", 999)
    elif change == "removed":
        del native.published[200]
    elif change == "registry_down":
        native.fail.add("lookup")
    elif change == "size":
        nodes.size -= 512
    elif change == "block_size":
        nodes.block = 520
    elif change == "no_geometry":
        nodes.fail[wire.DKIOCGETBLOCKCOUNT] = errno.ENOTTY
    elif change == "denied":
        nodes.open_error = errno.EACCES
    elif change == "not_permitted":
        nodes.open_error = errno.EPERM  # privacy consent (TCC) looks like this
    with pytest.raises(StorageError) as caught:
        backend.open(descriptor)
    assert caught.value.kind is kind
    for _path, fd in nodes.opened:  # the handle was closed on refusal
        with pytest.raises(OSError):
            os.fstat(fd)


def test_physical_block_size_is_optional(setup):
    _native, nodes, backend, _data = setup
    nodes.fail[wire.DKIOCGETPHYSICALBLOCKSIZE] = errno.ENOTTY
    opened = backend.open(_by_name(backend.discover(1))["disk4"])
    try:
        assert opened.physical_sector_size is None and opened.logical_sector_size == 512
    finally:
        opened.transport.close()
        opened.transport.close()  # idempotent


def test_only_descriptors_of_the_latest_discovery_open(setup):
    _native, _nodes, backend, _data = setup
    old = _by_name(backend.discover(1))["disk4"]
    backend.discover(2)
    with pytest.raises(StorageError) as caught:
        backend.open(old)
    assert caught.value.kind is ErrorKind.DEVICE_CHANGED


@pytest.mark.skipif(sys.platform == "darwin", reason="off macOS only")
def test_the_native_surface_is_never_loaded_off_macos():
    from recoverpy.lib.platforms.darwin.iokit import DarwinNative

    with pytest.raises(OSError):
        DarwinNative()
