"""sysfs inventory and backing graph on a synthetic tree (§15.3, §29.6)."""

import os

import pytest

from recoverpy.lib.platforms.linux.sysfs import Sysfs
from recoverpy.lib.storage.topology import Relation, prove

from .fakes import mapping, sysfs

pytestmark = pytest.mark.skipif(os.name == "nt", reason="sysfs symlink layout")


@pytest.fixture
def tree(tmp_path):
    return tmp_path, sysfs(tmp_path)


def _relation(s, a, b):
    graph, keys = s.collect([a, b])
    return prove(graph, keys[a], keys[b], ("fixture",)).relation


def test_relations_follow_backing_never_names(tree):
    root, _nodes = tree
    s = Sysfs(root)
    assert _relation(s, (8, 1), (8, 2)) is Relation.SHARED  # same disk
    assert _relation(s, (8, 0), (8, 16)) is Relation.DISJOINT  # two real disks
    assert _relation(s, (253, 0), (8, 0)) is Relation.SHARED  # dm backed by sda1
    assert _relation(s, (7, 0), (8, 16)) is Relation.UNKNOWN  # loop is never terminal
    assert s.snapshot((8, 0)).parents == ()  # holders are users, not backing


def test_lost_incarnation_or_inconsistent_index_is_not_disjoint(tree):
    root, nodes = tree
    s = Sysfs(root)
    (nodes["sdb"] / "diskseq").unlink()
    assert _relation(s, (8, 0), (8, 16)) is Relation.UNKNOWN
    link = root / "dev" / "block" / "8:2"
    link.unlink()
    link.symlink_to(nodes["sda1"])
    _graph, keys = s.collect([(8, 2)])
    assert (8, 2) not in keys


def test_broken_or_outside_slave_keeps_the_known_shared_parent(tree):
    root, nodes = tree
    (nodes["dm"] / "slaves" / "broken").symlink_to(root / "missing")
    outside = root / "not-device"
    outside.mkdir()
    (nodes["dm"] / "slaves" / "outside").symlink_to(outside)
    s = Sysfs(root)
    assert "slave_unverified" in s.snapshot((253, 0)).reasons
    assert _relation(s, (253, 0), (8, 0)) is Relation.SHARED


def test_inventory_lists_devices_with_sizes_and_mapper_labels(tree):
    root, _ = tree
    entries, failures = Sysfs(root).entries()
    by_name = {e.name: e for e in entries}
    assert failures == 0
    assert set(by_name) == {"sda", "sdb", "sda1", "sda2", "dm-0", "loop0", "loop1"}
    assert by_name["sda"].size_bytes == 8 << 20 and not by_name["sda"].partition
    assert by_name["sda1"].partition and by_name["sda1"].seq == 101  # inherits the disk
    assert by_name["dm-0"].virtual and by_name["dm-0"].label == "mapper/vault"


@pytest.mark.parametrize(
    ("uuid", "relation"),
    [
        ("LVM-vgidlvid", Relation.DISJOINT),
        ("CRYPT-LUKS2-0a-luks", Relation.DISJOINT),
        ("mpath-3600", Relation.UNKNOWN),
        ("part1-LVM-x", Relation.UNKNOWN),
        ("", Relation.UNKNOWN),
    ],
)
def test_only_lvm_and_dm_crypt_mappings_are_complete(tree, uuid, relation):
    root, nodes = tree
    mapping(root, 1, uuid, nodes["sdb"])
    s = Sysfs(root)
    assert _relation(s, (253, 1), (8, 1)) is relation
    assert _relation(s, (253, 1), (8, 16)) is Relation.SHARED


def test_mapping_stack_is_as_complete_as_its_weakest_layer(tree):
    root, nodes = tree
    crypt = mapping(root, 1, "CRYPT-LUKS2-0a-luks", nodes["sdb"])
    mapping(root, 2, "LVM-vgidlvid", crypt)
    mapping(root, 3, "LVM-vgidother", mapping(root, 4, "mpath-3600", nodes["sdb"]))
    mapping(root, 5, "LVM-vgidloop", nodes["loop"])
    mapping(root, 6, "LVM-vgidspan", nodes["sdb"], nodes["sda2"])
    s = Sysfs(root)
    assert _relation(s, (253, 2), (8, 1)) is Relation.DISJOINT
    assert _relation(s, (253, 3), (8, 1)) is Relation.UNKNOWN
    assert _relation(s, (253, 5), (8, 1)) is Relation.UNKNOWN
    assert _relation(s, (253, 6), (8, 1)) is Relation.SHARED  # one volume, two disks


def test_volume_with_a_classic_snapshot_is_never_complete(tree):
    """Writing to it also writes to the snapshot's storage, here on sda."""
    root, nodes = tree
    real = mapping(root, 1, "LVM-vgidlvid-real", nodes["sdb"])
    origin = mapping(root, 2, "LVM-vgidlvid", real)
    cow = mapping(root, 3, "LVM-vgidsnap-cow", nodes["sda2"])
    mapping(root, 4, "LVM-vgidsnap", real, cow)
    mapping(root, 5, "CRYPT-LUKS2-0a-luks", origin)
    s = Sysfs(root)
    for minor in (2, 5):
        graph, keys = s.collect([(253, minor), (8, 1)])
        proof = prove(graph, keys[253, minor], keys[8, 1], ("fixture",))
        assert proof.relation is Relation.UNKNOWN
        assert "snapshot_storage_unverified" in proof.reasons
    assert _relation(s, (253, 4), (8, 1)) is Relation.SHARED


def test_unverified_backing_of_a_complete_mapping_is_not_disjoint(tree):
    root, nodes = tree
    volume = mapping(root, 1, "LVM-vgidlvid", nodes["sdb"])
    (volume / "slaves" / "broken").symlink_to(root / "missing")
    assert _relation(Sysfs(root), (253, 1), (8, 1)) is Relation.UNKNOWN
