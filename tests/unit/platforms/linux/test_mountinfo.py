"""mountinfo/fdinfo parsers (reference §14.5, §29.5)."""

import random

import pytest

from recoverpy.lib.platforms.linux.mountinfo import (
    MountProofLost,
    parse_fdinfo,
    parse_mountinfo,
    unescape,
)

_ESC = {32: b"\\040", 9: b"\\011", 10: b"\\012", 92: b"\\134"}


def _escape(raw: bytes) -> bytes:
    return b"".join(_ESC.get(x, bytes([x])) for x in raw)


def test_escaped_mount_points_round_trip_exactly_once():
    rng = random.Random(2917)
    for _ in range(5000):
        name = b"/" + bytes(rng.choice([9, 10, 32, 92, 65, 66, 128, 255, 48, 52]) for _ in range(79))
        line = b"10 9 8:16 / " + _escape(name) + b" rw shared:3 future:opaque - vfat /dev/x rw\n"
        row = parse_mountinfo(line)[10]
        assert row.mountpoint == name and row.parent_id == 9 and row.dev == (8, 16)
        assert row.optional == (b"shared:3", b"future:opaque")
    assert unescape(b"a\\134040b") == b"a\\040b"


LINE = b"10 9 8:16 / /mnt rw - ext4 /dev/x rw\n"


@pytest.mark.parametrize(
    "payload",
    [
        LINE + LINE,
        LINE[:-1],
        LINE.replace(b" 9 ", b" -9 "),
        LINE.replace(b"8:16", b"8:16:1"),
        LINE.replace(b"/mnt", b"/mnt\\999"),
        LINE.replace(b" - ", b" -- "),
        LINE.replace(b"ext4", b"ext4 extra"),
        LINE.replace(b"/mnt", b"mnt"),
        b"",
    ],
)
def test_malformed_tables_are_rejected(payload):
    with pytest.raises(MountProofLost):
        parse_mountinfo(payload)


def test_pseudo_roots_are_accepted():
    line = b"622 32 0:5 net:[4026532906] /run/docker/netns/x rw shared:520 - nsfs nsfs rw\n"
    assert parse_mountinfo(line)[622].root == b"net:[4026532906]"


@pytest.mark.parametrize("data", [b"mnt_id: 0\n", b"mnt_id: 1\nmnt_id: 1\n", b"mnt_id: A\n", b"ino:1\n"])
def test_fdinfo_needs_exactly_one_positive_mount_id(data):
    with pytest.raises(MountProofLost):
        parse_fdinfo(data)
    assert parse_fdinfo(b"pos:\t0\nmnt_id:\t42\n") == 42
