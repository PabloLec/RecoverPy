"""The real Win32 bindings on the Windows runner (no sector of any disk is read).

Enumeration and metadata use query-only handles; reads go to an ordinary
temporary file. Raw reads of real devices stay a manual, attested gate (G4).
"""

from __future__ import annotations

import ctypes as C
import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="real Win32 API")

if sys.platform == "win32":
    from recoverpy.lib.platforms.windows import environment, inventory
    from recoverpy.lib.platforms.windows.api import (
        FILE_FLAG_BACKUP_SEMANTICS,
        FILE_READ_ATTRIBUTES,
        GENERIC_READ,
        SHARE_ALL,
        SHARE_DEVICE,
        NativeError,
    )
    from recoverpy.lib.platforms.windows.destination import WindowsDestination
    from recoverpy.lib.platforms.windows.device import WindowsRawBackend
    from recoverpy.lib.platforms.windows.proof import WindowsStorageProof, volume_of
    from recoverpy.lib.platforms.windows.win32 import Win32


@pytest.fixture(scope="module")
def api():
    return Win32()


def test_enumeration_is_complete_and_closes_everything(api):
    rows = inventory.volume_names(api)
    assert rows.complete and rows.names
    interfaces = inventory.disk_interfaces(api)
    assert interfaces
    disks = [inventory.describe_disk(api, name) for name in interfaces]
    assert all(d.size > 0 and d.sector >= 512 for d in disks)
    report = WindowsRawBackend(lambda: api).discover(1)
    assert {s.kind.value for s in report.sources} >= {"disk", "volume"}


def test_seek_and_read_on_a_regular_file(api, tmp_path):
    path = tmp_path / "data.bin"
    payload = bytes(range(256)) * 64
    path.write_bytes(payload)
    handle = api.open(str(path), GENERIC_READ, SHARE_DEVICE)
    try:
        owner = C.create_string_buffer(4096 + 4095)
        address = (C.addressof(owner) + 4095) // 4096 * 4096
        assert api.seek(handle, 8192) == 8192
        assert api.read(handle, address, 4096) == 4096
        assert C.string_at(address, 4096) == payload[8192:12288]
        assert api.seek(handle, len(payload)) == len(payload)
        assert api.read(handle, address, 4096) == 0  # EOF of an ordinary file
    finally:
        api.close(handle)
    with pytest.raises(NativeError) as caught:
        api.close(handle)
    assert caught.value.winerror == 6  # ERROR_INVALID_HANDLE, read right after
    with pytest.raises(NativeError) as caught:
        api.open(str(tmp_path / "missing"), GENERIC_READ, SHARE_DEVICE)
    assert caught.value.winerror == 2


def test_destination_volume_and_proof(api, tmp_path):
    rows = inventory.volume_names(api)
    pinned = api.open(str(tmp_path), FILE_READ_ATTRIBUTES, SHARE_ALL, FILE_FLAG_BACKUP_SEMANTICS)
    try:
        guid = volume_of(api, pinned)
        assert any(guid in name.lower() for name in rows.names)
        assert inventory.volume_extents(api, f"\\\\?\\Volume{{{guid}}}\\")
        proof = WindowsStorageProof(api).prove((0, 999, 0, 4096), pinned, ("ctx",))
        assert proof.relation.value in {"disjoint", "unknown"}  # disk 999 does not exist
    finally:
        api.close(pinned)


def test_destination_writes_with_two_proofs(api, tmp_path):
    seen = []

    def guard(handle):
        seen.append(volume_of(api, handle))

    report = WindowsDestination(api=api).write_new(
        str(tmp_path), "recoverpy-20260101-000000-00000000.bin", b"data", lambda: False, guard
    )
    assert report.created and report.error is None
    assert len(seen) == 2 and seen[0] == seen[1]
    assert os.path.getsize(report.path) == 4


def test_elevation_is_a_boolean_hint():
    assert environment.is_elevated() in (True, False)
