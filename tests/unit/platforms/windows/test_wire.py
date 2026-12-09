"""Windows reply decoders against independently built byte fixtures (§16.2, §23.4)."""

import random
from struct import pack, pack_into
from uuid import UUID

import pytest

from recoverpy.lib.platforms.windows import wire
from recoverpy.lib.platforms.windows.wire import Malformed

from .fakes import (
    FakeDisk,
    alignment,
    descriptor,
    device_number,
    extents,
    geometry,
    layout,
)

DISK = 32 << 30


def _gpt():
    out = bytearray(48 + 3 * 144)
    pack_into("<II", out, 0, 1, 3)
    pack_into("<qqI", out, 24, 4096, DISK - 8192, 128)
    for index in (0, 1):
        position = 48 + 144 * index
        start = (5 << 30) + index * 8192
        pack_into("<I4xqqI", out, position, 1, start, 8192, index + 1)
        out[position + 32 : position + 48] = UUID("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7").bytes_le
        out[position + 48 : position + 64] = UUID(int=index + 1).bytes_le
        name = "résultat 🚀".encode("utf-16-le")
        out[position + 72 : position + 72 + len(name)] = name
    pack_into("<I", out, 48 + 2 * 144, 1)  # third entry: zero type GUID, unused
    return bytes(out)


def _mbr():
    out = bytearray(48 + 4 * 144)
    pack_into("<II", out, 0, 0, 4)
    for index, kind in enumerate((0x0F, 0x07, 0x00, 0x83)):
        position = 48 + 144 * index
        start, length = (4096, 16384) if index == 0 else ((index + 1) * 4096, 4096)
        pack_into("<I4xqqI", out, position, 0, start, length, index + 1)
        out[position + 32] = kind
    return bytes(out)


def test_known_layouts_decode_exactly():
    style, parts = wire.drive_layout(_gpt(), len(_gpt()), DISK, 4096)
    assert style == 1
    assert [(p.start, p.end, p.number, p.guid, p.name) for p in parts] == [
        ((5 << 30) + i * 8192, (5 << 30) + (i + 1) * 8192, i + 1, UUID(int=i + 1), "résultat 🚀")
        for i in range(2)
    ]
    assert [p.number for p in wire.drive_layout(_mbr(), len(_mbr()), DISK, 4096)[1]] == [2, 4]
    raw = pack("<II", 2, 0) + bytes(40)
    assert wire.drive_layout(raw, 48, DISK, 4096) == (2, ())


def test_fixed_replies():
    assert wire.disk_extents(extents([(17, 5 << 30, (5 << 30) + 4096), (8, 8192, 20480)]), 56) == (
        wire.Extent(17, 5 << 30, (5 << 30) + 4096),
        wire.Extent(8, 8192, 20480),
    )
    found = wire.descriptor(descriptor(17, "NVME X"), 96)
    assert (found.removable, found.bus, found.vendor, found.product) == (False, 17, "ACME", "NVME X")
    assert wire.alignment(alignment(512, 4096), 28) == wire.Alignment(512, 4096, 0)
    assert wire.alignment(alignment(4096, 512), 28).physical is None  # never inferred
    assert wire.device_number(device_number(3), 12) == wire.DeviceNumber(7, 3, 0xFFFFFFFF)
    assert wire.geometry_ex(geometry(1 << 40, 512), 40) == (1 << 40, 512)
    assert wire.length_info(pack("<q", 1 << 33), 8) == 1 << 33
    with pytest.raises(Malformed):
        wire.length_info(pack("<q", 0), 8)


def test_overlapping_or_outside_partitions_reject_the_layout():
    disk = FakeDisk(0, bytearray(1 << 20), partitions=[(4096, 65536), (61440, 131072)])
    with pytest.raises(Malformed):
        wire.drive_layout(layout(disk), len(layout(disk)), 1 << 20, 512)
    disk.partitions = [(4096, 2 << 20)]
    with pytest.raises(Malformed):
        wire.drive_layout(layout(disk), len(layout(disk)), 1 << 20, 512)


CASES = [
    (_gpt(), lambda b, n: wire.drive_layout(b, n, DISK, 4096)),
    (_mbr(), lambda b, n: wire.drive_layout(b, n, DISK, 4096)),
    (extents([(17, 5 << 30, (5 << 30) + 4096), (8, 8192, 20480)]), wire.disk_extents),
    (descriptor(11, "SATA"), wire.descriptor),
    (alignment(512, 4096), wire.alignment),
    (device_number(3), wire.device_number),
    (geometry(1 << 40, 512), wire.geometry_ex),
]


def test_truncated_replies_never_decode_partial_records():
    for reply, decode in CASES:
        full = decode(reply, len(reply))
        for returned in range(len(reply)):
            try:
                partial = decode(reply, returned)
            except Malformed:
                continue
            # Only decoders that ignore trailing bytes may succeed, unchanged.
            assert partial == full


def test_random_corruption_is_rejected_or_bounded():
    rng = random.Random(6204)
    for _ in range(15000):
        reply, decode = rng.choice(CASES)
        mutated = bytearray(reply)
        for _ in range(rng.randrange(1, 10)):
            mutated[rng.randrange(len(mutated))] = rng.randrange(256)
        returned = rng.randrange(-2, len(mutated) + 3) if rng.randrange(2) else len(mutated)
        try:
            result = decode(bytes(mutated), returned)
        except Malformed:
            continue
        if isinstance(result, tuple) and result and isinstance(result[0], int) and len(result) == 2:
            _style, parts = result
            if isinstance(parts, tuple):
                for part in parts:
                    assert 0 <= part.start < part.end <= DISK


def test_multi_sz_is_strict_utf16_with_a_real_terminator():
    text = "C:\\foo\0D:\\🚀\0\0"
    raw = text.encode("utf-16-le")
    assert wire.multi_sz(raw, len(raw) // 2) == ("C:\\foo", "D:\\🚀")
    assert wire.multi_sz(b"\0\0", 1) == ()
    for bad in (b"A\0", b"A\0\0\0B\0", b"\x00\xd8\0\0\0\0"):
        with pytest.raises(Malformed):
            wire.multi_sz(bad, len(bad) // 2)
    with pytest.raises(Malformed):
        wire.multi_sz("a\0\0evil".encode("utf-16-le"), 7, exact=True)
    rng = random.Random(23011)
    for _ in range(5000):
        names = tuple(
            "".join(rng.choices("abé漢🚀𐐷", k=rng.randint(1, 16))) for _ in range(rng.randrange(8))
        )
        value = "".join(name + "\0" for name in names) + "\0"
        units = len(value.encode("utf-16-le")) // 2
        padded = value.encode("utf-16-le") + b"\0\0" * rng.randrange(1, 10)
        assert wire.multi_sz(padded, units, exact=True) == names
        if units > 1:
            with pytest.raises(Malformed):
                wire.multi_sz(padded, units - 1, exact=True)


def test_volume_paths():
    name = "\\\\?\\Volume{12345678-1234-1234-ABCD-123456789abc}\\"
    assert wire.volume_name(name) == name
    assert wire.volume_guid(name + "dir\\file") == "12345678-1234-1234-abcd-123456789abc"
    for bad in ("C:\\", "\\\\?\\Volume{x}\\", "\\\\?\\UNC\\server\\share\\"):
        with pytest.raises(Malformed):
            wire.volume_guid(bad)
    with pytest.raises(Malformed):
        wire.volume_name(name[:-1])
    raw = (name + "dir\0").encode("utf-16-le") + b"\xff\xff" * 4
    assert wire.final_path(raw, len(name) + 3) == name + "dir"
    with pytest.raises(Malformed):
        wire.final_path(raw, len(name) + 2)  # terminator not where announced


def test_retry_grows_only_on_size_codes():
    from recoverpy.lib.platforms.windows.api import NativeError

    trace = []

    def call(capacity):
        trace.append(capacity)
        if capacity < 16384:
            raise NativeError(234, "ioctl")
        return b"x" * 8

    assert wire.retry(call) == b"x" * 8 and trace == [4096, 8192, 16384]
    for code in (5, 87):
        with pytest.raises(NativeError) as caught:
            wire.retry(lambda _n, code=code: (_ for _ in ()).throw(NativeError(code, "x")))
        assert caught.value.winerror == code
    with pytest.raises(Malformed):
        wire.retry(lambda _n: (_ for _ in ()).throw(NativeError(122, "x")), cap=16384)


# One targeted defect per case, applied to a reply that decodes (§28.2 W).
def _gpt_with(**changes):
    out = bytearray(_gpt())
    second = 48 + 144
    if "guid" in changes:
        out[second + 48 : second + 64] = UUID(int=changes["guid"]).bytes_le
    if "number" in changes:
        pack_into("<I", out, second + 24, changes["number"])
    if "usable_start" in changes:
        pack_into("<qq", out, 24, changes["usable_start"], DISK - changes["usable_start"] - 8192)
    if "start" in changes:
        pack_into("<qq", out, second + 8, *changes["start"])
    return bytes(out)


@pytest.mark.parametrize("defect", [
    {"guid": 1},  # the GUID of the first partition
    {"number": 1},  # the number of the first partition
    {"usable_start": 6 << 30},  # partitions before the GPT usable area
    {"start": ((5 << 30) + 8192 + 512, 8192)},  # not aligned on the 4096-byte sector
    {"start": ((5 << 30) + 8192, 0)},  # empty partition
])
def test_one_defect_rejects_the_gpt_layout(defect):
    assert len(wire.drive_layout(_gpt(), len(_gpt()), DISK, 4096)[1]) == 2
    reply = _gpt_with(**defect)
    with pytest.raises(Malformed):
        wire.drive_layout(reply, len(reply), DISK, 4096)


def test_returned_bytes_beyond_the_buffer_are_never_trusted():
    with pytest.raises(Malformed):
        wire.length_info(pack("<q", 1 << 33), 16)


@pytest.mark.parametrize("rows", [[], [(3, 8192, 8192)]])
def test_volume_without_a_real_extent_is_rejected(rows):
    with pytest.raises(Malformed):
        wire.disk_extents(extents(rows), 8 + 24 * len(rows))


def test_descriptor_raw_length_must_fit_the_declared_size():
    reply = bytearray(descriptor(17, "NVME X"))
    pack_into("<I", reply, 32, 61)  # 36 + 61 > 96
    with pytest.raises(Malformed):
        wire.descriptor(bytes(reply), len(reply))


def test_a_label_offset_inside_the_header_is_not_text():
    reply = bytearray(descriptor(17, "NVME X"))
    pack_into("<I", reply, 12, 28)  # vendor offset pointing at the bus type field
    found = wire.descriptor(bytes(reply), len(reply))
    assert found.vendor is None and found.product == "NVME X"


def test_partitions_may_touch_both_ends_of_the_usable_area():
    reply = bytearray(_gpt())
    pack_into("<qq", reply, 24, 5 << 30, 16384)  # exactly the two partitions
    parts = wire.drive_layout(bytes(reply), len(reply), DISK, 4096)[1]
    assert [(p.start, p.end) for p in parts] == [(5 << 30, (5 << 30) + 8192),
                                                 ((5 << 30) + 8192, (5 << 30) + 16384)]


@pytest.mark.parametrize("header", [(3, 3), (2, 3)])  # unknown style; RAW with entries
def test_an_impossible_layout_header_is_rejected(header):
    reply = bytearray(_gpt())
    pack_into("<II", reply, 0, *header)
    with pytest.raises(Malformed):
        wire.drive_layout(bytes(reply), len(reply), DISK, 4096)


def test_partition_number_zero_and_mixed_entry_styles_are_rejected():
    reply = _gpt_with(number=0)
    with pytest.raises(Malformed):
        wire.drive_layout(reply, len(reply), DISK, 4096)
    mixed = bytearray(_gpt())
    pack_into("<I", mixed, 48 + 144, 0)  # an MBR entry in a GPT layout
    with pytest.raises(Malformed):
        wire.drive_layout(bytes(mixed), len(mixed), DISK, 4096)


def test_an_unused_entry_before_used_ones_is_skipped_not_the_end():
    reply = bytearray(_gpt())
    reply[48 + 32 : 48 + 48] = bytes(16)  # first entry: zero type GUID
    parts = wire.drive_layout(bytes(reply), len(reply), DISK, 4096)[1]
    assert [p.number for p in parts] == [2]


def test_an_invalid_utf16_partition_name_is_unknown_not_empty():
    reply = bytearray(_gpt())
    reply[48 + 72 : 48 + 144] = b"\x00\xd8" + bytes(70)  # lone surrogate
    parts = wire.drive_layout(bytes(reply), len(reply), DISK, 4096)[1]
    assert parts[0].name is None and parts[1].name == "résultat 🚀"
