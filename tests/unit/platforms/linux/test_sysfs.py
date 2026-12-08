"""sysfs inventory and backing graph on a synthetic tree (§15.3, §29.6)."""

import os

import pytest

from recoverpy.lib.platforms.linux.sysfs import Sysfs
from recoverpy.lib.storage.topology import Relation, prove

from .fakes import sysfs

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
