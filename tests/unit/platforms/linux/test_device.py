"""Linux block backend on synthetic sysfs/procfs and an image posing as a device.

No real device is ever opened: `stat`, `fstat` and the ioctls are injected so
an ordinary temporary file stands for a block node; reads still go through
`os.pread` on that file.
"""

from __future__ import annotations

import errno
import os
import stat
import struct
import sys
from types import SimpleNamespace

import pytest

from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.storage.models import MountState, SourceKind
from recoverpy.lib.storage.service import StorageService

from .fakes import mount_line, procfs, sysfs

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="Linux device numbers (dev_t layout)"
)

if sys.platform.startswith("linux"):
    from recoverpy.lib.platforms.linux import device as linux_device
    from recoverpy.lib.platforms.linux.device import (
        BLKGETDISKSEQ,
        BLKGETSIZE64,
        BLKPBSZGET,
        BLKSSZGET,
        LinuxBlockBackend,
    )


class FakeBlock:
    """Device numbers and ioctl answers for files standing in for nodes."""

    def __init__(self, tmp_path, data: bytes, *, logical=512, seq=101):
        self.image = tmp_path / "backing.img"
        self.image.write_bytes(data)
        self.dev = (8, 1)
        self.logical = logical
        self.size = len(data)
        self.seq = seq
        self.ino = os.stat(self.image).st_ino
        self.fail: dict[int, int] = {}

    def _status(self):
        return SimpleNamespace(
            st_mode=stat.S_IFBLK | 0o660, st_rdev=os.makedev(*self.dev), st_ino=self.ino
        )

    def stat_path(self, path):
        if path.endswith("/sda1"):
            return self._status()
        raise FileNotFoundError(errno.ENOENT, "missing")

    def open_device(self, path, flags):
        assert flags & (os.O_WRONLY | os.O_RDWR) == 0  # read-only, always
        return os.open(self.image, os.O_RDONLY)

    def fstat(self, fd):
        os.fstat(fd)  # a closed fd still fails like the real call
        return self._status()

    def ioctl(self, fd, request, buffer, mutate):
        assert mutate is True
        if request in self.fail:
            raise OSError(self.fail[request], "ioctl")
        values = {
            BLKGETSIZE64: struct.pack("=Q", self.size),
            BLKSSZGET: struct.pack("=i", self.logical),
            BLKPBSZGET: struct.pack("=I", 4096),
        }
        if request == BLKGETDISKSEQ:
            if self.seq is None:
                raise OSError(errno.ENOTTY, "unsupported")
            values[request] = struct.pack("=Q", self.seq)
        buffer[:] = values[request]
        return 0


@pytest.fixture
def setup(tmp_path):
    sys_root = tmp_path / "sys"
    sys_root.mkdir()
    sysfs(sys_root)
    proc = procfs(
        tmp_path / "proc",
        mount_line(20, (8, 2), b"/data", b"ext4") + mount_line(21, (0, 40), b"/run", b"tmpfs"),
    )
    data = bytes(range(256)) * 64  # 16 KiB, 32 sectors
    fake = FakeBlock(tmp_path, data)

    def make(**kwargs):
        return LinuxBlockBackend(
            sysfs_root=sys_root,
            proc_root=proc,
            dev_root=tmp_path / "dev",
            open_device=fake.open_device,
            fstat=fake.fstat,
            stat_path=fake.stat_path,
            ioctl=fake.ioctl,
            **kwargs,
        )

    return make, fake, data


def _source(report, label):
    return next(s for s in report.sources if s.label == label)


def test_discovery_reports_kinds_mounts_and_technical_loops(setup):
    make, _, _ = setup
    report = make().discover(1)
    assert report.complete and not report.errors
    labels = {s.label: s for s in report.sources}
    assert set(labels) == {"sda", "sdb", "sda1", "sda2", "mapper/vault", "loop0"}
    assert [s.label for s in report.sources if s.technical] == ["loop0"]
    assert labels["sda"].kind is SourceKind.PHYSICAL_DISK
    assert labels["sda1"].kind is SourceKind.PARTITION
    assert labels["mapper/vault"].kind is SourceKind.LOGICAL_VOLUME
    assert labels["sda2"].mount_state is MountState.MOUNTED
    assert labels["sda2"].mount_points == ("/data",) and labels["sda2"].filesystem == "ext4"
    assert labels["sda1"].mount_state is MountState.UNMOUNTED


def test_open_reads_through_the_session_and_freezes_geometry(setup):
    make, fake, data = setup
    backend = make()
    descriptor = _source(backend.discover(1), "sda1")
    service = StorageService({backend.name: backend})
    source = service.open(descriptor)
    try:
        info = source.info
        assert info.kind is SourceKind.PARTITION and info.raw
        assert info.size == len(data) and info.view.alignment == 512
        assert (info.logical_sector_size, info.physical_sector_size) == (512, 4096)
        assert info.baseline.identity == (8, 1, 101)
        assert source.read_exact(1000, 600) == data[1000:1600]  # aligned underneath
        assert source.check_health().value == "valid"
        fake.seq = 999  # new medium in the same drive
        assert source.check_health().value == "source changed"
    finally:
        source.request_close()
        source.finish_close()


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        (lambda fake: setattr(fake, "dev", (8, 2)), ErrorKind.DEVICE_CHANGED),
        (lambda fake: setattr(fake, "seq", 7), ErrorKind.DEVICE_CHANGED),
        (lambda fake: setattr(fake, "size", 1000), ErrorKind.INVALID_GEOMETRY),
        # Same node and incarnation, media gone (a loop device detached).
        (lambda fake: setattr(fake, "size", 0), ErrorKind.NO_MEDIA),
        (lambda fake: setattr(fake, "logical", 520), ErrorKind.INVALID_GEOMETRY),
        (lambda fake: fake.fail.update({BLKGETSIZE64: errno.EIO}), ErrorKind.NATIVE_ERROR),
        (lambda fake: fake.fail.update({BLKSSZGET: errno.EACCES}), ErrorKind.ACCESS_DENIED),
    ],
)
def test_open_refuses_another_device_or_unusable_geometry(setup, change, kind):
    make, fake, _ = setup
    backend = make()
    descriptor = _source(backend.discover(1), "sda1")
    change(fake)
    with pytest.raises(StorageError) as caught:
        backend.open(descriptor)
    assert caught.value.kind is kind


def test_optional_capabilities_absent_do_not_fail_the_open(setup):
    make, fake, _ = setup
    fake.seq = None
    fake.fail[BLKPBSZGET] = errno.ENOTTY
    backend = make()
    opened = backend.open(_source(backend.discover(1), "sda1"))
    try:
        assert opened.physical_sector_size is None
        assert opened.baseline.identity == (8, 1, -1)
    finally:
        opened.transport.close()


def test_only_descriptors_of_the_latest_discovery_open(setup):
    make, _, _ = setup
    backend = make()
    old = _source(backend.discover(1), "sda1")
    backend.discover(2)
    with pytest.raises(StorageError) as caught:
        backend.open(old)
    assert caught.value.kind is ErrorKind.DEVICE_CHANGED


def test_unsupported_ioctl_abi_is_refused(setup, monkeypatch):
    make, _, _ = setup
    monkeypatch.setattr(linux_device, "ABI_SUPPORTED", False)
    backend = make()
    with pytest.raises(StorageError) as caught:
        backend.open(_source(backend.discover(1), "sda1"))
    assert caught.value.kind is ErrorKind.UNSUPPORTED_SOURCE
