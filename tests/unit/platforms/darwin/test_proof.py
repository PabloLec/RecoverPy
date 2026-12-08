"""macOS destination proof over the fake registry (no IOKit, no disk)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from recoverpy.lib.platforms.darwin.api import Entry
from recoverpy.lib.platforms.darwin.proof import DarwinStorageProof, media_nodes
from recoverpy.lib.storage.topology import Relation

from .fakes import MOUNTS, FakeNative

CTX = ("request",)
APFS_DATA, STICK, OTHER, DEVFS, NAS = range(10, 15)


@pytest.fixture
def native():
    fake = FakeNative.mac()
    fake.directories = dict(zip((APFS_DATA, STICK, OTHER, DEVFS, NAS), MOUNTS, strict=True))
    return fake


def _prove(native, registry_id, directory):
    return DarwinStorageProof(native).prove((registry_id, 0x1000004), directory, CTX)


@pytest.mark.parametrize(
    ("source", "directory", "expected"),
    [
        (100, APFS_DATA, Relation.SHARED),  # disk0 backs the APFS container
        (101, APFS_DATA, Relation.SHARED),  # its APFS partition
        (102, APFS_DATA, Relation.SHARED),  # the synthesized container itself
        (200, STICK, Relation.SHARED),  # whole stick, folder on its partition
        (100, STICK, Relation.DISJOINT),  # internal disk -> FAT stick
        (401, STICK, Relation.DISJOINT),  # exFAT partition -> FAT stick
        (200, OTHER, Relation.DISJOINT),
        (200, APFS_DATA, Relation.UNKNOWN),  # APFS destination is never complete
        (103, STICK, Relation.UNKNOWN),  # APFS volume source
        (300, STICK, Relation.UNKNOWN),  # disk image: backing file unknown
        (200, DEVFS, Relation.UNKNOWN),
        (200, NAS, Relation.UNKNOWN),
    ],
)
def test_relations_follow_io_media_providers(native, source, directory, expected):
    assert _prove(native, source, directory).relation is expected


def test_unknown_carries_reasons_and_digest_binds_the_evidence(native):
    proof = _prove(native, 200, APFS_DATA)
    assert "virtual_apfs" in proof.reasons
    assert "filesystem_dependencies_unverified" in proof.reasons
    assert _prove(native, 200, APFS_DATA).digest == proof.digest
    # Another destination, another source or another registry state: new digest.
    assert _prove(native, 400, APFS_DATA).digest != proof.digest
    native.entries[21] = replace(native.entries[21], class_name="IOBlockStorageDriver2")
    assert _prove(native, 200, APFS_DATA).digest == proof.digest  # class not in evidence
    native.entries[200] = replace(native.entries[200], parents=(21, 31))
    assert _prove(native, 200, APFS_DATA).digest != proof.digest
    assert "destination_medium_unresolved" in _prove(native, 200, DEVFS).reasons


def test_incomplete_or_lost_observations_are_never_disjoint(native):
    native.entries[41] = Entry(41, "IOBlockStorageDriver", False, None, (40,), False)
    assert _prove(native, 400, STICK).relation is Relation.UNKNOWN
    native.budget = 3
    assert _prove(native, 100, STICK).relation is Relation.UNKNOWN
    native.budget = 256
    del native.entries[100]  # the opened medium left the registry
    proof = _prove(native, 100, STICK)
    assert proof.relation is Relation.UNKNOWN and "source_incarnation_changed" in proof.reasons
    del native.published[201]  # destination medium no longer published
    assert _prove(native, 200, STICK).relation is Relation.UNKNOWN
    native.fail.add("fstatfs")
    assert _prove(native, 200, OTHER).relation is Relation.UNKNOWN
    assert DarwinStorageProof(native).prove((8, 1, 3), STICK, CTX).relation is Relation.UNKNOWN


def test_shared_wins_even_when_the_closure_is_incomplete(native):
    native.entries[11] = Entry(11, "IOBlockStorageDriver", False, None, (10,), False)
    assert _prove(native, 100, APFS_DATA).relation is Relation.SHARED


def test_media_nodes_mark_only_rooted_whole_media_terminal(native):
    nodes = {n.key: n for n in media_nodes(native.ancestry(tuple(native.published)))}
    terminals = sorted(k for k, n in nodes.items() if n.terminal)
    assert terminals == ["mac-media:100", "mac-media:200", "mac-media:400"]
    assert nodes["mac-media:102"].parents == ("mac-media:101",)
    assert nodes["mac-media:103"].reasons == ("virtual_apfs",)
    assert nodes["mac-media:300"].reasons == ("virtual_diskimage",)
