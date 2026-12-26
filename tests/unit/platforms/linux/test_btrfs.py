"""Btrfs destinations on synthetic sysfs/procfs (reference §15.3)."""

import errno
import os
import stat
import struct
import sys
import uuid
from types import SimpleNamespace

import pytest

from recoverpy.lib.storage.topology import Relation

from .fakes import FSID, block, btrfs, mount_line, procfs, sysfs

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="Linux device numbers (dev_t layout)"
)

if sys.platform.startswith("linux"):
    from recoverpy.lib.platforms.linux.btrfs import BTRFS_IOC_FS_INFO
    from recoverpy.lib.platforms.linux.proof import LinuxStorageProof

SDA1 = (8, 1, 101)
CTX = ("request",)
MOUNT_DEV, SUBVOLUME_DEV = (0, 40), (0, 41)  # never the same number on Btrfs


class Setup:
    """A directory of a Btrfs subvolume, on the disks of the fake sysfs."""

    def __init__(self, tmp_path, fd):
        self.fd = fd
        self.root = tmp_path / "sys"
        self.root.mkdir()
        self.proc = tmp_path / "proc"
        self.nodes = sysfs(self.root)
        self.count = 1
        self.fsid = FSID
        self.before_ioctl = lambda: None

    def ioctl(self, fd, request, buffer):
        assert (fd, request, len(buffer)) == (self.fd, BTRFS_IOC_FS_INFO, 1024)
        assert not any(buffer)
        self.before_ioctl()
        struct.pack_into("=QQ16s", buffer, 0, 99, self.count, uuid.UUID(self.fsid).bytes)
        return 0

    def prove(self, source=SDA1, directory_dev=SUBVOLUME_DEV, fstype=b"btrfs"):
        procfs(self.proc, mount_line(30, MOUNT_DEV, b"/out", fstype), {self.fd: 30})
        inode = os.fstat(self.fd).st_ino

        def fstat(_fd):
            return SimpleNamespace(
                st_mode=stat.S_IFDIR | 0o700, st_dev=os.makedev(*directory_dev), st_ino=inode
            )

        probe = LinuxStorageProof(self.root, self.proc, fstat=fstat, ioctl=self.ioctl)
        return probe.prove(source, self.fd, CTX)


@pytest.fixture
def setup(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    fd = os.open(out, os.O_RDONLY | os.O_DIRECTORY)
    yield Setup(tmp_path, fd)
    os.close(fd)


def test_single_device_on_another_disk_is_disjoint(setup):
    btrfs(setup.root, setup.nodes["sdb"])
    proof = setup.prove()
    assert proof.relation is Relation.DISJOINT
    assert not proof.reasons


def test_any_member_on_the_source_disk_is_shared(setup):
    btrfs(setup.root, setup.nodes["sdb"], setup.nodes["sda2"])
    setup.count = 2
    assert setup.prove().relation is Relation.SHARED


def test_all_members_on_other_disks_are_disjoint(setup):
    sdc = block(setup.root, "pci/z/block/sdc", (8, 32), seq=110)
    btrfs(setup.root, setup.nodes["sdb"], sdc)
    setup.count = 2
    assert setup.prove().relation is Relation.DISJOINT


def _state(name, value):
    return lambda folder: (folder / "devinfo" / "1" / name).write_text(value)


@pytest.mark.parametrize(
    "spoil",
    [
        _state("missing", "1\n"),
        _state("replace_target", "1\n"),
        lambda folder: (folder / "devinfo" / "1" / "missing").unlink(),
        lambda folder: (folder / "devinfo" / "2").mkdir(),
        lambda folder: (folder / "exclusive_operation").write_text("device add\n"),
        lambda folder: (folder / "exclusive_operation").unlink(),
    ],
)
def test_unsettled_filesystem_needs_consent(setup, spoil):
    spoil(btrfs(setup.root, setup.nodes["sdb"]))
    proof = setup.prove()
    assert proof.relation is Relation.UNKNOWN
    assert "btrfs_members_incomplete" in proof.reasons


def test_incomplete_members_still_reveal_a_shared_disk(setup):
    btrfs(setup.root, setup.nodes["sda2"])
    setup.count = 2
    assert setup.prove().relation is Relation.SHARED


@pytest.mark.parametrize("count", [0, 2])
def test_member_count_must_match_the_kernel(setup, count):
    btrfs(setup.root, setup.nodes["sdb"])
    setup.count = count
    assert setup.prove().relation is Relation.UNKNOWN


def test_unverified_member_is_not_disjoint(setup):
    folder = btrfs(setup.root, setup.nodes["sdb"])
    (folder / "devices" / "sdb").unlink()
    (folder / "devices" / "sdb").symlink_to(setup.root / "missing")
    proof = setup.prove()
    assert proof.relation is Relation.UNKNOWN
    assert "btrfs_member_unverified" in proof.reasons


def test_filesystem_absent_from_sysfs_is_unknown(setup):
    btrfs(setup.root, setup.nodes["sdb"])
    setup.fsid = "ffffffff-4455-6677-8899-aabbccddeeff"
    proof = setup.prove()
    assert proof.relation is Relation.UNKNOWN
    assert "btrfs_members_unavailable" in proof.reasons


def test_refused_request_is_unknown(setup):
    btrfs(setup.root, setup.nodes["sdb"])

    def refuse():
        raise OSError(errno.ENOTTY, "refused")

    setup.before_ioctl = refuse
    proof = setup.prove()
    assert proof.relation is Relation.UNKNOWN
    assert "btrfs_members_unavailable" in proof.reasons


def test_device_added_during_the_proof_is_unknown(setup):
    folder = btrfs(setup.root, setup.nodes["sdb"])
    calls = []

    def add_on_second_call():
        calls.append(1)
        if len(calls) == 2:
            (folder / "devices" / "sda2").symlink_to(setup.nodes["sda2"])

    setup.before_ioctl = add_on_second_call
    proof = setup.prove()
    assert proof.relation is Relation.UNKNOWN
    assert proof.reasons == frozenset({"filesystem_devices_changed"})


def test_only_btrfs_may_differ_from_the_mount_table(setup):
    btrfs(setup.root, setup.nodes["sdb"])
    assert setup.prove(directory_dev=(8, 16)).reasons == frozenset({"observation_failed"})


def test_other_anonymous_filesystem_must_match_the_mount_table(setup):
    assert setup.prove(fstype=b"overlay").reasons == frozenset({"observation_failed"})
