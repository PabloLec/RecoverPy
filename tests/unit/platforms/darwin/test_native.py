"""The real IOKit / CoreFoundation / libSystem bindings on the macOS runner.

Inventory, provider walks and statfs only: no device node is opened and no
sector of any disk is read. Raw reads of a real medium stay a manual,
attested gate (G5).
"""

from __future__ import annotations

import os
import sys

import pytest

from recoverpy.lib.platforms.darwin import wire
from recoverpy.lib.platforms.darwin.device import DarwinRawBackend
from recoverpy.lib.platforms.darwin.iokit import DarwinNative
from recoverpy.lib.platforms.darwin.proof import DarwinStorageProof
from recoverpy.lib.storage.topology import Relation

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="real IOKit")


@pytest.fixture(scope="module")
def native():
    return DarwinNative()


def test_io_media_inventory_is_stable_and_well_typed(native):
    found = native.media()
    assert found.stable, found.errors
    assert found.rows
    ids = [m.registry_id for m in found.rows]
    assert len(set(ids)) == len(ids)
    for media in found.rows:
        assert wire.BSD_NAME.fullmatch(media.bsd)
        assert media.size is None or media.size >= 0
        assert media.block is None or media.block >= 512
    whole = [m for m in found.rows if m.whole]
    assert whole and all(isinstance(m.whole, bool) for m in found.rows)
    again = native.lookup(whole[0].bsd)
    assert again is not None and again.registry_id == whole[0].registry_id
    assert native.lookup("disk999999") is None


def test_provider_walk_reaches_the_registry_root(native):
    rows = native.media().rows
    ancestry = native.ancestry(tuple(m.registry_id for m in rows))
    assert ancestry.complete
    for media in rows:
        assert ancestry.entries[media.registry_id].media
    assert any(not e.parents for e in ancestry.entries.values())
    assert all(e.class_name for e in ancestry.entries.values())
    assert native.ancestry((2**64 - 1,)).complete is False  # no such entry


def test_statfs_layout_matches_the_kernel(native, tmp_path):
    mounts = native.mounts()
    root = next(m for m in mounts if m.point == b"/")
    assert wire.bsd_of_mount_source(root.source) is not None
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        mount = native.fstatfs(fd)
        assert mount in mounts
        # f_fsid.val[0] is the st_dev of every object on that filesystem.
        assert mount.fsid[0] == os.fstat(fd).st_dev
    finally:
        os.close(fd)


def test_discovery_lists_raw_nodes_without_opening_them(native):
    report = DarwinRawBackend(lambda: native).discover(1)
    assert report.sources
    assert all(s.locator.startswith("/dev/rdisk") for s in report.sources)
    assert any(s.mount_points for s in report.sources)


def test_the_medium_holding_a_folder_is_shared_with_it(native, tmp_path):
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        bsd = wire.bsd_of_mount_source(native.fstatfs(fd).source)
        assert bsd is not None
        media = native.lookup(bsd)
        assert media is not None
        proof = DarwinStorageProof(native).prove((media.registry_id, 0), fd, ("ctx",))
        assert proof.relation is Relation.SHARED
    finally:
        os.close(fd)
