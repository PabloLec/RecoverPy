"""sysfs inventory and backing graph on a synthetic tree."""

import os

import pytest

from recoverpy.lib.platforms.linux import sysfs as sysfs_module
from recoverpy.lib.platforms.linux.sysfs import Sysfs
from recoverpy.lib.storage.topology import Relation, closure, prove

from .fakes import block, mapping, sysfs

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


def test_inventory_lists_devices_with_sizes_and_labels(tree):
    root, nodes = tree
    (nodes["sda"] / "device").mkdir()
    (nodes["sda"] / "device" / "model").write_text("Samsung SSD 990 \n")
    entries, failures = Sysfs(root).entries()
    by_name = {e.name: e for e in entries}
    assert failures == 0
    assert set(by_name) == {"sda", "sdb", "sda1", "sda2", "dm-0", "loop0", "loop1"}
    assert by_name["sda"].size_bytes == 8 << 20 and not by_name["sda"].partition
    assert by_name["sda"].label == "sda (Samsung SSD 990)" and by_name["sdb"].label == "sdb"
    assert by_name["sda1"].label == "sda1"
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


def _reasons(s, dev):
    graph, keys = s.collect([dev])
    return closure(graph, keys[dev]).reasons


def test_snapshot_origin_is_seen_among_several_backing_devices(tree):
    root, nodes = tree
    real = mapping(root, 1, "LVM-vgidlvid-real", nodes["sdb"])
    mapping(root, 2, "LVM-vgidlvid", real, nodes["sdb"])
    nvme = block(root, "pci/z/block/nvme0n1", (259, 0), seq=9)  # sorted after the volume
    mapping(root, 3, "LVM-vgidlvid", real, nvme)
    s = Sysfs(root)
    assert "snapshot_storage_unverified" in _reasons(s, (253, 2))
    assert "snapshot_storage_unverified" in _reasons(s, (253, 3))


@pytest.mark.parametrize("cap", ["MAX_DEVICES", "MAX_EDGES", "MAX_LINKS"])
def test_a_reached_budget_is_never_complete(tree, monkeypatch, cap):
    root, nodes = tree
    sdc = block(root, "pci/z/block/sdc", (8, 32), seq=110)
    mapping(root, 1, "LVM-vgidlvid", nodes["sdb"], sdc)
    enough = {"MAX_DEVICES": 3, "MAX_EDGES": 2, "MAX_LINKS": 2}[cap]
    s = Sysfs(root)
    monkeypatch.setattr(sysfs_module, cap, enough)
    assert _reasons(s, (253, 1)) == frozenset()
    monkeypatch.setattr(sysfs_module, cap, enough - 1)
    graph, keys = s.collect([(253, 1)])
    # Over the edge budget the device itself is dropped: no key, no proof.
    assert (253, 1) not in keys or not closure(graph, keys[253, 1]).complete


def test_edge_budget_covers_the_whole_walk(tree, monkeypatch):
    root, nodes = tree
    crypt = mapping(root, 1, "CRYPT-LUKS2-0a-luks", nodes["sdb"])
    mapping(root, 2, "LVM-vgidlvid", crypt)
    s = Sysfs(root)
    monkeypatch.setattr(sysfs_module, "MAX_EDGES", 2)
    assert _reasons(s, (253, 2)) == frozenset()
    monkeypatch.setattr(sysfs_module, "MAX_EDGES", 1)
    assert "collection_budget" in _reasons(s, (253, 2))


@pytest.mark.parametrize("reading", [2, 3])
def test_a_device_that_changes_during_the_observation_is_dropped(tree, monkeypatch, reading):
    root, nodes = tree
    s = Sysfs(root)
    snapshot, readings = s.snapshot, []

    def changing(dev):
        if dev == (8, 16):
            readings.append(dev)
            if len(readings) == reading:
                (nodes["sdb"] / "diskseq").write_text("999\n")
        return snapshot(dev)

    monkeypatch.setattr(s, "snapshot", changing)
    # Listed first and last: the other devices are still observed.
    _graph, keys = s.collect([(8, 2), (8, 16), (8, 1)])
    assert set(keys) == {(8, 0), (8, 1), (8, 2)}


def test_unverified_partition_data_is_never_complete(tree):
    root, nodes = tree
    (nodes["sda1"] / "partition").write_text("0\n")
    (nodes["sda2"] / "slaves").mkdir()
    (nodes["sda2"] / "slaves" / "sdb").symlink_to(nodes["sdb"])
    (nodes["sdb"] / "diskseq").write_text("0\n")
    s = Sysfs(root)
    assert "partition_unverified" in _reasons(s, (8, 1))
    assert "partition_has_slaves" in _reasons(s, (8, 2))
    assert "diskseq_unverified" in _reasons(s, (8, 16))


def test_partition_of_an_unverified_disk_is_never_complete(tree):
    root, _nodes = tree
    (root / "dev" / "block" / "8:0").unlink()
    s = Sysfs(root)
    assert {"partition_parent_unverified", "partition_parent_incomplete"} <= _reasons(s, (8, 1))


def test_inventory_reads_flags_and_counts_unusable_entries(tree):
    root, nodes = tree
    (nodes["sda"] / "removable").write_text("1\n")
    (nodes["sda"] / "ro").write_text("1\n")
    (nodes["sda1"] / "removable").write_text("1\n")
    (nodes["sdb"] / "removable").write_text("0\n")
    for name, devname in (("sda2", "/etc/passwd"), ("loop", "../sda")):
        (nodes[name] / "uevent").write_text(f"DEVNAME={devname}\n")
    entries, failures = Sysfs(root).entries()
    by_name = {entry.name: entry for entry in entries}
    assert failures == 2
    assert "sda2" not in by_name and "loop0" not in by_name
    assert by_name["sda"].removable and by_name["sda"].read_only
    assert not by_name["sda1"].removable  # a property of the whole disk only
    assert not by_name["sdb"].removable and not by_name["sdb"].read_only
