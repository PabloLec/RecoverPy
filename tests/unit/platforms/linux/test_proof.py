"""Linux destination proof on synthetic sysfs/procfs (§15.2–3, §29)."""

import os
import stat
import sys
from types import SimpleNamespace

import pytest

from recoverpy.lib.storage.topology import Relation

from .fakes import mapping, mount_line, procfs, sysfs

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


def _probe(tmp_path, fd, dev, fstype, source=b"none", options=b"rw", jbd2=()):
    sys_root = tmp_path / "sys"
    if not sys_root.exists():
        sys_root.mkdir()
        sysfs(sys_root)
    proc = tmp_path / "proc"
    if proc.exists():
        for item in sorted(proc.rglob("*"), reverse=True):
            item.rmdir() if item.is_dir() else item.unlink()
        proc.rmdir()
    procfs(proc, mount_line(30, dev, b"/out", fstype, source, options), {fd: 30})
    for name in jbd2:
        (proc / "fs" / "jbd2" / name).mkdir(parents=True)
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
    changed = probe.prove((8, 1, 55), directory, CTX)
    assert changed.relation is Relation.UNKNOWN
    assert changed.reasons == frozenset({"source_incarnation_changed"})
    unsupported = probe.prove((8, 1), directory, CTX)
    assert unsupported.relation is Relation.UNKNOWN
    assert unsupported.reasons == frozenset({"source_identity_unsupported"})
    (tmp_path / "proc" / "self" / "mountinfo").write_bytes(b"garbage")
    broken = probe.prove(SDA1, directory, CTX)
    assert broken.relation is Relation.UNKNOWN
    assert broken.reasons == frozenset({"observation_failed"})
    # Every refusal is bound to its request.
    assert broken.digest != probe.prove(SDA1, directory, ("o",)).digest
    assert changed.digest != probe.prove((8, 1, 55), directory, ("o",)).digest


def test_digest_binds_the_request(tmp_path, directory):
    probe = _probe(tmp_path, directory, (8, 16), b"ext4")
    assert probe.prove(SDA1, directory, CTX).digest == probe.prove(SDA1, directory, CTX).digest
    assert probe.prove(SDA1, directory, CTX).digest != probe.prove(SDA1, directory, ("o",)).digest
    # Another source with the same destination is another proof.
    assert probe.prove(SDA1, directory, CTX).digest != probe.prove((8, 2, 101), directory, CTX).digest


@pytest.mark.parametrize(
    ("jbd2", "relation"),
    [
        (("sdb-8",), Relation.DISJOINT),  # journal: inode 8 of sdb
        (("sdb-8", "sda1-8"), Relation.DISJOINT),
        (("sdc",), Relation.UNKNOWN),  # external journal device
        ((), Relation.UNKNOWN),  # no journal entry at all
        (("sdb-x8", "sdb", "sdb1-8", "sd-8"), Relation.UNKNOWN),  # not "<sdb>-<inode>"
        (("sdb-٨",), Relation.UNKNOWN),  # a Unicode digit is not an inode number
        (("sdc-8",), Relation.UNKNOWN),  # the internal journal of another filesystem
    ],
)
def test_ext4_on_another_disk_is_disjoint_only_with_an_internal_journal(
    tmp_path, directory, jbd2, relation
):
    proof = _probe(tmp_path, directory, (8, 16), b"ext4", jbd2=jbd2).prove(SDA1, directory, CTX)
    assert proof.relation is relation
    assert ("auxiliary_devices_unverified" in proof.reasons) is (relation is Relation.UNKNOWN)


@pytest.mark.parametrize(
    ("options", "relation"),
    [
        (b"rw,attr2,inode64,logbufs=8,noquota", Relation.DISJOINT),
        (b"rw,logdev=/dev/sdc1,noquota", Relation.UNKNOWN),
        (b"rw,rtdev=/dev/sdc2", Relation.UNKNOWN),
    ],
)
def test_xfs_on_another_disk_is_disjoint_without_external_log_or_realtime_device(
    tmp_path, directory, options, relation
):
    proof = _probe(tmp_path, directory, (8, 16), b"xfs", options=options).prove(SDA1, directory, CTX)
    assert proof.relation is relation


def test_a_proven_journal_never_hides_a_shared_disk(tmp_path, directory):
    proof = _probe(tmp_path, directory, (8, 2), b"ext4", jbd2=("sda2-8",)).prove(SDA1, directory, CTX)
    assert proof.relation is Relation.SHARED


def test_ext2_never_proves_a_single_device(tmp_path, directory):
    proof = _probe(tmp_path, directory, (8, 16), b"ext2", jbd2=("sdb-8",)).prove(SDA1, directory, CTX)
    assert proof.relation is Relation.UNKNOWN
    assert "auxiliary_devices_unverified" in proof.reasons


def test_ext4_on_an_encrypted_volume_of_another_disk_is_disjoint(tmp_path, directory):
    sys_root = tmp_path / "sys"
    sys_root.mkdir()
    crypt = mapping(sys_root, 1, "CRYPT-LUKS2-0a-luks", sysfs(sys_root)["sdb"])
    mapping(sys_root, 2, "LVM-vgidlvid", crypt)
    probe = _probe(tmp_path, directory, (253, 2), b"ext4", jbd2=("dm-2-8",))
    assert probe.prove(SDA1, directory, CTX).relation is Relation.DISJOINT
    assert probe.prove((8, 16, 102), directory, CTX).relation is Relation.SHARED
