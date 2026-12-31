"""Windows inventory and raw backend over the scripted Win32 surface.

The fake checks the call contract (read access for the IOCTLs that need
it, seek before read, ownership); reads land in the real aligned buffer.
"""

from __future__ import annotations

import pytest

from recoverpy.lib.platforms.windows import inventory, wire
from recoverpy.lib.platforms.windows.api import ConfigError, NativeError
from recoverpy.lib.platforms.windows.device import (
    LAYER_DISK,
    WindowsRawBackend,
    extents_of,
    identity_of,
)
from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.storage.models import MountState, SourceKind
from recoverpy.lib.storage.service import StorageService

from .fakes import FakeApi, FakeDisk, FakeVolume

MIB = 1 << 20
GUID_C = "11111111-2222-3333-4444-555555555555"


def _pattern(size: int) -> bytearray:
    return bytearray((bytes(range(251)) * (size // 251 + 1))[:size])


@pytest.fixture
def api():
    disk0 = FakeDisk(0, _pattern(4 * MIB), partitions=[(MIB, 2 * MIB), (2 * MIB, 3 * MIB)])
    disk1 = FakeDisk(1, _pattern(2 * MIB), sector=4096, bus=7, product="USB STICK")
    volume = FakeVolume(GUID_C, [(0, MIB, 2 * MIB)], mounts=["C:\\"], label="System")
    return FakeApi([disk0, disk1], [volume])


def _by_label(report, prefix):
    return next(s for s in report.sources if s.label.startswith(prefix))


def test_inventory_lists_disks_volumes_and_mount_points(api):
    assert inventory.disk_interfaces(api) == ("\\\\?\\disk#fake0", "\\\\?\\disk#fake1")
    rows = inventory.volume_names(api)
    assert rows.complete and rows.names == (f"\\\\?\\Volume{{{GUID_C}}}\\",)
    assert inventory.mount_paths(api, rows.names[0]) == ("C:\\",)
    disk = inventory.describe_disk(api, "\\\\?\\disk#fake1")
    assert (disk.number, disk.size, disk.sector, disk.device.bus_name) == (1, 2 * MIB, 4096, "usb")
    assert not api.handles  # every query handle closed


def test_inventory_growth_and_partial_failures(api):
    api.volumes[GUID_C].mounts = ["C:\\" + "x" * 300 + "\\"]
    assert inventory.mount_paths(api, api.volumes[GUID_C].name)[0].endswith("x\\")
    calls = []
    original = api.interface_list

    def flaky(capacity):
        calls.append(capacity)
        if len(calls) == 1:
            raise ConfigError(0x1A, "list")
        return original(capacity)

    api.interface_list = flaky
    assert len(inventory.disk_interfaces(api)) == 2 and len(calls) == 2
    api.interface_list = lambda capacity: (_ for _ in ()).throw(ConfigError(0x1A, "list"))
    with pytest.raises(wire.Malformed):
        inventory.disk_interfaces(api)

    def broken_next(handle, capacity):
        raise NativeError(5, "FindNextVolumeW")

    api.find_next_volume = broken_next
    rows = inventory.volume_names(api)
    assert not rows.complete and len(rows.names) == 1 and not api.handles


def test_discovery_kinds_labels_and_free_partitions(api):
    report = WindowsRawBackend(lambda: api).discover(1)
    assert report.complete
    labels = [s.label for s in report.sources]
    assert labels == [
        "PhysicalDrive0 (FAKE DISK)",
        "PhysicalDrive0 partition 2 part2",  # partition 1 is the C: volume
        "PhysicalDrive1 (USB STICK)",
        "C:\\ System",
    ]
    disk0, part, disk1, volume = report.sources
    assert disk0.kind is SourceKind.PHYSICAL_DISK and disk0.mount_state is MountState.MOUNTED
    assert disk1.mount_state is MountState.UNMOUNTED
    assert part.kind is SourceKind.PARTITION and part.size_hint == MIB
    assert volume.kind is SourceKind.LOGICAL_VOLUME and volume.filesystem == "NTFS"
    assert volume.locator == f"\\\\?\\Volume{{{GUID_C}}}"  # no trailing slash to open
    assert not api.handles


def test_standard_user_still_sees_disks_without_partition_tables(api):
    api.read_denied = True
    report = WindowsRawBackend(lambda: api).discover(1)
    assert report.complete
    assert [s.kind for s in report.sources].count(SourceKind.PARTITION) == 0


@pytest.mark.parametrize(("prefix", "base"), [("PhysicalDrive0 (", 0), ("PhysicalDrive0 partition", 2 * MIB), ("C:", MIB)])
def test_open_reads_the_exact_bytes_of_each_layer(api, prefix, base):
    backend = WindowsRawBackend(lambda: api)
    descriptor = _by_label(backend.discover(1), prefix)
    source = StorageService({backend.name: backend}).open(descriptor)
    try:
        info = source.info
        assert info.view.alignment == 512 and info.physical_sector_size == 4096
        data = api.disks[0].data
        assert source.read_exact(1000, 5000) == bytes(data[base + 1000 : base + 6000])
        assert source.check_health().value == "valid"
    finally:
        source.request_close()
        source.finish_close()
    assert not api.handles


def test_open_refuses_a_different_disk_or_vanished_partition(api):
    backend = WindowsRawBackend(lambda: api)
    report = backend.discover(1)
    disk = _by_label(report, "PhysicalDrive1")
    part = _by_label(report, "PhysicalDrive0 partition")
    api.disks[1].reported = 5  # renumbered behind the same interface
    with pytest.raises(StorageError) as caught:
        backend.open(disk)
    assert caught.value.kind is ErrorKind.DEVICE_CHANGED
    api.disks[0].partitions = [(MIB, 2 * MIB)]
    with pytest.raises(StorageError) as caught:
        backend.open(part)
    assert caught.value.kind is ErrorKind.NATIVE_ERROR
    assert not api.handles


def test_short_reads_and_seek_mismatch_publish_nothing(api):
    backend = WindowsRawBackend(lambda: api)
    opened = backend.open(_by_label(backend.discover(1), "PhysicalDrive1"))
    try:
        api.short_reads = True
        with pytest.raises(StorageError) as caught:
            opened.transport.read_native(0, 4096)
        assert caught.value.kind is ErrorKind.SHORT_READ
        api.short_reads = False
        api.bad_seek = True
        with pytest.raises(StorageError):
            opened.transport.read_native(4096, 4096)
        api.bad_seek = False
        with pytest.raises(StorageError) as caught:
            opened.transport.read_native(512, 4096)  # unaligned for a 4Kn disk
        assert caught.value.kind is ErrorKind.INVALID_REQUEST
        assert opened.transport.read_native(4096, 4096) == bytes(api.disks[1].data[4096:8192])
    finally:
        opened.transport.close()
        opened.transport.close()  # idempotent: one native close
    assert len(api.closed) == len(set(api.closed))


def test_access_denied_and_stale_descriptors(api):
    backend = WindowsRawBackend(lambda: api)
    old = _by_label(backend.discover(1), "PhysicalDrive1")
    api.read_denied = True
    with pytest.raises(StorageError) as caught:
        backend.open(_by_label(backend.discover(2), "PhysicalDrive1"))
    assert caught.value.kind is ErrorKind.ACCESS_DENIED
    with pytest.raises(StorageError) as caught:
        backend.open(old)
    assert caught.value.kind is ErrorKind.DEVICE_CHANGED


def test_identity_encoding_round_trips():
    extents = (wire.Extent(3, 0, 4096), wire.Extent(4, 8192, 16384))
    assert extents_of(identity_of(LAYER_DISK, extents)) == (LAYER_DISK, extents)
    for bad in ((), (0, 1, 2), (9, 1, 0, 4096), (0, 1, 4096, 0)):
        assert extents_of(bad) is None
