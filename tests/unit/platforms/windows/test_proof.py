"""Windows destination proof and pinned-handle destination over the fake API."""

from __future__ import annotations

import os

import pytest

from recoverpy.lib.platforms.windows.api import FILE_FLAG_BACKUP_SEMANTICS
from recoverpy.lib.platforms.windows.destination import WindowsDestination
from recoverpy.lib.platforms.windows.device import (
    LAYER_DISK,
    LAYER_PARTITION,
    LAYER_VOLUME,
    identity_of,
)
from recoverpy.lib.platforms.windows.proof import WindowsStorageProof
from recoverpy.lib.platforms.windows.wire import Extent
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.topology import Relation

from .fakes import FakeApi, FakeDisk, FakeVolume

MIB = 1 << 20
SYSTEM = "11111111-2222-3333-4444-555555555555"
USB = "99999999-8888-7777-6666-555555555555"
SPACES = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
CTX = ("request",)


@pytest.fixture
def api():
    disks = [
        FakeDisk(0, bytearray(4 * MIB), bus=17),
        FakeDisk(1, bytearray(2 * MIB), bus=7),
        FakeDisk(2, bytearray(2 * MIB), bus=16),  # Storage Spaces
    ]
    volumes = [
        FakeVolume(SYSTEM, [(0, MIB, 3 * MIB)]),
        FakeVolume(USB, [(1, 0, 2 * MIB)]),
        FakeVolume(SPACES, [(2, 0, 2 * MIB)]),
    ]
    directories = {"C:\\out": SYSTEM, "E:\\out": USB, "S:\\out": SPACES, "\\\\nas\\share": None}
    return FakeApi(disks, volumes, directories)


def _prove(api, source, directory):
    handle = api.open(directory, 0x80, 7, FILE_FLAG_BACKUP_SEMANTICS)
    try:
        return WindowsStorageProof(api).prove(source, handle, CTX)
    finally:
        api.close(handle)


DISK0 = identity_of(LAYER_DISK, (Extent(0, 0, 4 * MIB),))
PART0 = identity_of(LAYER_PARTITION, (Extent(0, 3 * MIB, 4 * MIB),))
VOLUME_USB = identity_of(LAYER_VOLUME, (Extent(1, 0, 2 * MIB),))


def test_relations_follow_disks_under_volumes(api):
    assert _prove(api, DISK0, "C:\\out").relation is Relation.SHARED
    assert _prove(api, PART0, "C:\\out").relation is Relation.SHARED  # same disk
    assert _prove(api, DISK0, "E:\\out").relation is Relation.DISJOINT
    assert _prove(api, VOLUME_USB, "C:\\out").relation is Relation.DISJOINT
    assert not api.handles


def test_virtual_or_unresolved_storage_is_unknown(api):
    spaces = _prove(api, DISK0, "S:\\out")
    assert spaces.relation is Relation.UNKNOWN and "bus_storage_spaces" in spaces.reasons
    assert _prove(api, DISK0, "\\\\nas\\share").relation is Relation.UNKNOWN
    api.disks[1].reported = 4  # renumbered between enumeration and proof
    assert _prove(api, DISK0, "E:\\out").relation is Relation.UNKNOWN
    assert _prove(api, (1, 2), "E:\\out").relation is Relation.UNKNOWN


def test_digest_binds_volume_and_request_not_the_directory(api):
    api.directories["C:\\other"] = SYSTEM
    first = _prove(api, PART0, "C:\\out")
    assert first.digest == _prove(api, PART0, "C:\\other").digest
    assert first.digest != _prove(api, DISK0, "C:\\out").digest


NAME = "recoverpy-20260101-000000-00000000.bin"


def never():
    return False


def test_destination_proves_the_pinned_directory_then_the_created_file(api, tmp_path):
    directory = str(tmp_path)
    api.directories[directory] = USB
    file_handles = []

    def os_handle(fd):
        handle = api.open(directory, 0x80, 7, FILE_FLAG_BACKUP_SEMANTICS)
        file_handles.append(handle)
        return handle

    seen = []

    def guard(parent):
        seen.append(api.handles[parent].target)

    report = WindowsDestination(api=api, os_handle=os_handle).write_new(
        directory, NAME, b"data", never, guard
    )
    assert report.created and report.error is None and len(seen) == 2
    assert (tmp_path / NAME).read_bytes() == b"data"
    for handle in file_handles:
        api.close(handle)
    assert not api.handles  # the pinned directory handle was released


def test_destination_refusal_and_unpinnable_directory(api, tmp_path):
    directory = str(tmp_path)
    api.directories[directory] = SYSTEM
    refused = StorageError(ErrorKind.SHARED_STORAGE, Stage.EXPORT)
    report = WindowsDestination(api=api, os_handle=lambda fd: 0).write_new(
        directory, NAME, b"data", never, lambda parent: refused
    )
    assert not report.created and report.error is refused and not os.listdir(directory)
    report = WindowsDestination(api=api).write_new(str(tmp_path / "missing"), NAME, b"x", never)
    assert not report.created and report.error.kind is ErrorKind.OUTPUT_ERROR
    assert not api.handles


VHD = "bbbbbbbb-1111-2222-3333-444444444444"
DISK3 = identity_of(LAYER_DISK, (Extent(3, 0, 2 * MIB),))


def _mount_vhd(api, hosts, *, number=3, bus=15, guid=VHD):
    """A mounted virtual disk whose file is on the volumes `hosts`."""
    api.disks[number] = FakeDisk(number, bytearray(2 * MIB), bus=bus, hosts=hosts)
    api.volumes[guid] = FakeVolume(guid, [(number, 0, 2 * MIB)])
    api.directories[f"V{number}:\\out"] = guid


@pytest.mark.parametrize("bus", [14, 15])
def test_virtual_disk_shares_the_disk_of_its_file(api, bus):
    _mount_vhd(api, [SYSTEM], bus=bus)
    assert _prove(api, DISK3, "C:\\out").relation is Relation.SHARED  # next to its file
    assert _prove(api, DISK0, "V3:\\out").relation is Relation.SHARED  # into it
    assert not api.handles


def test_virtual_disk_inside_a_virtual_disk_is_followed(api):
    _mount_vhd(api, [SYSTEM])
    _mount_vhd(api, [VHD], number=4, guid="cccccccc-1111-2222-3333-444444444444")
    assert _prove(api, DISK0, "V4:\\out").relation is Relation.SHARED


@pytest.mark.parametrize(
    ("hosts", "reason"),
    [
        ([USB], None),  # stored elsewhere: still no proof that it is all of it
        ([], None),
        (None, "virtual_disk_host_unavailable"),
        (["dddddddd-1111-2222-3333-444444444444"], "virtual_disk_host_unverified"),
        ([VHD], None),  # hosted by itself: nonsense, never a proof
    ],
)
def test_virtual_disk_is_never_proven_distinct(api, hosts, reason):
    _mount_vhd(api, hosts)
    proof = _prove(api, DISK0, "V3:\\out")
    assert proof.relation is Relation.UNKNOWN
    assert "bus_file-backed_virtual" in proof.reasons
    assert reason is None or reason in proof.reasons


def test_one_verified_host_is_enough_to_refuse(api):
    _mount_vhd(api, ["dddddddd-1111-2222-3333-444444444444", SYSTEM])
    assert _prove(api, DISK0, "V3:\\out").relation is Relation.SHARED


def test_hosting_chain_beyond_the_disk_budget_is_unknown(api, monkeypatch):
    _mount_vhd(api, [SYSTEM])
    monkeypatch.setattr("recoverpy.lib.platforms.windows.proof.MAX_DISKS", 2)
    assert _prove(api, VOLUME_USB, "V3:\\out").relation is Relation.UNKNOWN
