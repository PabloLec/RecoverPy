"""Pure Darwin decoders: CF string extents, iterator ownership, ABI layouts."""

from __future__ import annotations

import ctypes as C
import random
import sys
from collections import Counter

import pytest

from recoverpy.lib.platforms.darwin import wire
from recoverpy.lib.platforms.darwin.wire import Malformed


@pytest.mark.parametrize(
    ("payload", "units", "converted", "used"),
    [(b"disk0", 5, 5, 5), (b"disk123s2s3" + b"\0" * 8, 11, 11, 11)],
)
def test_bsd_names_decode_exactly_the_reported_extent(payload, units, converted, used):
    assert wire.decode_bsd(payload, units, converted, used) == payload[:used].decode()


@pytest.mark.parametrize(
    "args",
    [
        (b"disk2\0evil", 10, 10, 10),  # NUL inside: never truncated to "disk2"
        (b"disk2\0", 6, 6, 6),
        (b"disk2", 6, 5, 5),  # partial conversion
        (b"disk2", 5, 5, -1),
        (b"disk2", 5, 5, 6),  # used beyond the buffer
        (b"disk2\xff", 6, 6, 6),
        (b"disk", 4, 4, 4),
        (b"", 0, 0, 0),
        (b"disk1", 129, 129, 5),
        (b"disk0" + b"x" * 1024, 5, 5, 5),  # buffer above the cap
        (b"rdisk0", 6, 6, 6),
        (b"disk0s", 6, 6, 6),
    ],
)
def test_malformed_bsd_names_are_refused(args):
    with pytest.raises(Malformed):
        wire.decode_bsd(*args)


def test_text_is_strict_utf8_of_the_reported_extent():
    label = "Données 🧪".encode()
    assert wire.decode_text(label + b"junk", 9, 9, len(label)) == "Données 🧪"
    assert wire.decode_text(b"", 0, 0, 0) == ""
    for args in [(b"a\0b", 3, 3, 3), (b"\xff", 1, 1, 1), (b"ab", 2, 1, 2)]:
        with pytest.raises(Malformed):
            wire.decode_text(*args)


def test_class_names_and_mount_sources():
    assert wire.decode_class(b"IOMedia\0" + b"\0" * 120) == "IOMedia"
    for raw in [b"\0" * 128, b"x" * 128, b"x" * 129, b"Bad\xff\0"]:
        with pytest.raises(Malformed):
            wire.decode_class(raw)
    assert wire.bsd_of_mount_source(b"/dev/disk3s5") == "disk3s5"
    for source in [b"/dev/rdisk3", b"devfs", b"//u@nas/s", b"/dev/disk3s5/x", b"/dev/disk\xff"]:
        assert wire.bsd_of_mount_source(source) is None


def _run_scenario(scenario: list[tuple[int, bool]]) -> None:
    acquired: list[tuple[int, int]] = []
    freed: list[tuple[int, int]] = []
    active: dict[tuple[int, int], list[int | bool]] = {}
    step = 0

    def factory():
        nonlocal step
        count, ok = scenario[step]
        step += 1
        it = (step, -1)
        acquired.append(it)
        active[it] = [count, ok, 0]
        return it

    def advance(it):
        n, _ok, i = active[it]
        if i >= n:
            return None
        active[it][2] = int(i) + 1
        obj = (it[0], int(i))
        acquired.append(obj)
        return obj

    def describe(obj):
        if obj[1] == 2:
            raise Malformed("fault injected")
        return obj

    report = wire.collect(
        factory, advance, lambda it: bool(active[it][1]), describe, freed.append, attempts=3
    )
    assert Counter(acquired) == Counter(freed)
    expected = next((i for i, (_n, ok) in enumerate(scenario, 1) if ok), None)
    assert report.stable == (expected is not None)
    assert all(obj[0] == (expected or 3) for obj in report.rows)
    if expected is not None:
        assert step == expected
        assert report.complete == (scenario[expected - 1][0] <= 2)
    else:
        assert not report.complete


def test_iterator_retry_never_merges_generations_and_releases_everything():
    rng = random.Random(3107)
    for _ in range(600):
        _run_scenario([(rng.randrange(0, 12), rng.choice((True, False))) for _ in range(3)])


def test_cap_releases_the_extra_object_and_is_incomplete():
    released: list = []
    report = wire.collect(
        lambda: 99, lambda it: 1, lambda it: False, lambda o: o, released.append,
        attempts=1, cap=4,
    )
    assert not report.stable and report.rows == (1,) * 4
    assert released == [1] * 5 + [99]


def test_dkioc_codes_follow_the_bsd_ior_macro():
    # Values of <sys/disk.h> on macOS (IOC_OUT, length, group 'd').
    assert wire.DKIOCGETBLOCKSIZE == 0x40046418
    assert wire.DKIOCGETBLOCKCOUNT == 0x40086419
    assert wire.DKIOCGETPHYSICALBLOCKSIZE == 0x4004644D


def test_statfs_layout_is_the_64_bit_inode_one():
    S = wire.StatFS
    assert C.sizeof(S) == 2168
    offsets = {name: getattr(S, name).offset for name in ("fsid", "flags", "fstypename", "mntonname", "mntfromname", "flags_ext")}
    assert offsets == {
        "fsid": 48, "flags": 64, "fstypename": 72, "mntonname": 88,
        "mntfromname": 1112, "flags_ext": 2136,
    }
    entry = S()
    entry.mntfromname = b"/dev/disk4s1"
    entry.mntonname = "/Volumes/clé".encode()
    entry.fstypename = b"msdos"
    entry.fsid[0], entry.fsid[1] = -5, 7
    mount = wire.mount_of(entry)
    assert mount == wire.Mount(b"/dev/disk4s1", "/Volumes/clé".encode(), b"msdos", (-5, 7))


@pytest.mark.skipif(sys.platform == "darwin", reason="off macOS only")
def test_the_native_surface_is_never_loaded_off_macos():
    from recoverpy.lib.platforms.darwin.iokit import DarwinNative

    with pytest.raises(OSError):
        DarwinNative()
