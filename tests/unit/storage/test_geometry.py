import random

import pytest

from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.storage.geometry import (
    MAX_LOGICAL_READ,
    MAX_NATIVE_TRANSFER,
    MAX_OFFSET,
    View,
    plan_read,
    progress_percent,
)
from recoverpy.lib.storage.reader import read_view


@pytest.mark.parametrize(
    "args",
    [
        (True, 0, 1),  # bool is not an int here
        (-1, 0, 0),
        (MAX_OFFSET + 1, 0, 0),
        (100, 50, 51),  # view exceeds parent
        (100, 101, 0),
        (1.0, 0, 0),
    ],
)
def test_view_rejects_invalid_bounds(args):
    with pytest.raises(StorageError) as info:
        View(*args)
    assert info.value.kind is ErrorKind.INVALID_GEOMETRY


def test_raw_view_must_be_aligned():
    View(8192, 512, 4096, alignment=512)
    for args in ((8193, 0, 512, 512), (8192, 100, 512, 512), (8192, 0, 500, 512)):
        with pytest.raises(StorageError):
            View(*args)
    with pytest.raises(StorageError):
        View(4096, 0, 4096, alignment=0)


@pytest.mark.parametrize(
    ("alignment", "expected"),
    [(512, (12288, 1024, 57, 569)), (4096, (12288, 4096, 57, 569))],
)
def test_reference_alignment_examples(alignment, expected):
    view = View(1 << 20, 0, 1 << 20, alignment)
    (segment,) = plan_read(view, 12345, 512)
    assert (segment.offset, segment.length, segment.start, segment.end) == expected


def test_boundaries_and_budgets():
    view = View(1000, 0, 1000)
    assert plan_read(view, 1000, 0) == ()
    assert plan_read(view, 1000, 10) == ()  # read_at clips: empty at EOF
    with pytest.raises(StorageError):
        plan_read(view, 1000, 1, exact=True)
    with pytest.raises(StorageError):
        plan_read(view, 1001, 0)
    with pytest.raises(StorageError):
        plan_read(view, 0, MAX_LOGICAL_READ + 1)
    with pytest.raises(StorageError):
        plan_read(view, True, 1)  # type: ignore[arg-type]
    assert plan_read(view, 990, 100)[-1].end - plan_read(view, 990, 100)[-1].start == 10


def test_segments_are_bounded_and_aligned():
    view = View(MAX_LOGICAL_READ * 2, 0, MAX_LOGICAL_READ * 2, 4096)
    segments = plan_read(view, 4095, MAX_LOGICAL_READ)
    assert all(0 < s.length <= MAX_NATIVE_TRANSFER for s in segments)
    assert all(s.offset % 4096 == 0 and s.length % 4096 == 0 for s in segments)
    assert sum(s.end - s.start for s in segments) == MAX_LOGICAL_READ


def test_sub_view_never_reads_outside_the_view():
    view = View(1 << 16, 4096, 8192, 512)
    for offset in (0, 1, 511, 8191):
        for segment in plan_read(view, offset, 8192):
            assert 4096 <= segment.offset and segment.offset + segment.length <= 4096 + 8192


def test_reads_match_a_byte_oracle_for_random_views():
    rng = random.Random(20261207)
    for _ in range(2000):
        alignment = rng.choice([1, 512, 4096])
        parent_blocks = rng.randint(1, 64)
        parent_size = parent_blocks * alignment if alignment > 1 else rng.randint(0, 2048)
        parent = rng.randbytes(parent_size)
        base_blocks = rng.randint(0, len(parent) // alignment)
        size_blocks = rng.randint(0, len(parent) // alignment - base_blocks)
        base, size = base_blocks * alignment, size_blocks * alignment
        view = View(len(parent), base, size, alignment)
        offset = rng.randint(0, size)
        length = rng.randint(0, 3 * alignment + 5)

        def transport(position, n, alignment=alignment, base=base, size=size, parent=parent):
            assert position % alignment == 0 and n % alignment == 0
            assert base <= position and position + n <= base + size
            return parent[position : position + n]

        data = read_view(view, transport, offset, length, exact=False, raw=alignment > 1, checkpoint=lambda: None)
        assert data == parent[base + offset : base + min(size, offset + length)]


def test_reads_above_4_gib_use_exact_offsets():
    size = (5 << 30) + 4096
    view = View(size, 0, size, 4096)
    calls = []

    def transport(position, n):
        calls.append((position, n))
        return bytes(n)

    read_view(view, transport, (4 << 30) + 5, 10, exact=True, raw=True, checkpoint=lambda: None)
    assert calls == [((4 << 30), 4096)]


def test_progress_uses_exact_integers():
    huge = MAX_OFFSET
    assert (huge - 1) / huge == 1.0  # the float trap
    assert progress_percent(huge - 1, huge, completed=False) == 99
    assert progress_percent(huge, huge, completed=False) == 99
    assert progress_percent(0, 0, completed=False) == 0
    assert progress_percent(0, 0, completed=True) == 100
    assert progress_percent(50, 100, completed=False) == 50
