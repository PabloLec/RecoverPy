"""Linux destination proof on synthetic sysfs/procfs (§15.2–3, §29)."""

import os
import stat
import sys
from types import SimpleNamespace

import pytest

from recoverpy.lib.storage.topology import Relation

from .fakes import mount_line, procfs, sysfs

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="Linux device numbers (dev_t layout)"
)

if sys.platform.startswith("linux"):
    from recoverpy.lib.platforms.linux.proof import LinuxStorageProof

SDA1 = (8, 1, 101)  # partition of sda, incarnation 101
CTX = ("request",)


@pytest.fixture
def directory(tmp_path):
    path = tmp_path / "out"
    path.mkdir()
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    yield fd
    os.close(fd)


def _probe(tmp_path, fd, dev, fstype, source=b"none"):
    sys_root = tmp_path / "sys"
    if not sys_root.exists():
        sys_root.mkdir()
        sysfs(sys_root)
    proc = tmp_path / "proc"
    if proc.exists():
        for item in sorted(proc.rglob("*"), reverse=True):
            item.rmdir() if item.is_dir() else item.unlink()
        proc.rmdir()
    procfs(proc, mount_line(30, dev, b"/out", fstype, source), {fd: 30})
    real = os.fstat(fd)

    def fstat(target):
        assert target == fd
        return SimpleNamespace(
            st_mode=stat.S_IFDIR | 0o700, st_dev=os.makedev(*dev), st_ino=real.st_ino
        )

    return LinuxStorageProof(sys_root, proc, fstat=fstat)


def test_same_disk_is_shared_whatever_the_filesystem(tmp_path, directory):
    proof = _probe(tmp_path, directory, (8, 2), b"vfat").prove(SDA1, directory, CTX)
    assert proof.relation is Relation.SHARED


def test_other_disk_with_single_device_filesystem_is_disjoint(tmp_path, directory):
    proof = _probe(tmp_path, directory, (8, 16), b"vfat").prove(SDA1, directory, CTX)
    assert proof.relation is Relation.DISJOINT


def test_other_disk_with_possible_auxiliary_devices_needs_consent(tmp_path, directory):
    proof = _probe(tmp_path, directory, (8, 16), b"ext4").prove(SDA1, directory, CTX)
    assert proof.relation is Relation.UNKNOWN
    assert "auxiliary_devices_unverified" in proof.reasons


def test_mapped_volume_over_the_source_disk_is_shared(tmp_path, directory):
    proof = _probe(tmp_path, directory, (253, 0), b"ext4").prove(SDA1, directory, CTX)
    assert proof.relation is Relation.SHARED


def test_anonymous_device_is_unknown(tmp_path, directory):
    probe = _probe(tmp_path, directory, (0, 45), b"tmpfs")
    assert probe.prove(SDA1, directory, CTX).relation is Relation.UNKNOWN


def test_changed_source_incarnation_or_bad_procfs_is_unknown(tmp_path, directory):
    probe = _probe(tmp_path, directory, (8, 16), b"vfat")
    assert probe.prove((8, 1, 55), directory, CTX).relation is Relation.UNKNOWN
    (tmp_path / "proc" / "self" / "mountinfo").write_bytes(b"garbage")
    assert probe.prove(SDA1, directory, CTX).relation is Relation.UNKNOWN


def test_digest_binds_the_request(tmp_path, directory):
    probe = _probe(tmp_path, directory, (8, 16), b"ext4")
    assert probe.prove(SDA1, directory, CTX).digest == probe.prove(SDA1, directory, CTX).digest
    assert probe.prove(SDA1, directory, CTX).digest != probe.prove(SDA1, directory, ("o",)).digest
