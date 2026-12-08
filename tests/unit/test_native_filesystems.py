"""The filesystem witness of the native bench, on an ordinary folder."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts" / "qualification" / "native"))

from filesystems import (
    FILLER,
    Markers,
    first_per_block,
    occurrences,
    seed_and_transition,
)


def test_markers_are_unique_per_run_and_distinct():
    first, second = Markers.unique(), Markers.unique()
    assert len(set(first.named().values())) == 4
    assert first.live != second.live


def test_file_operations_leave_the_expected_logical_state(tmp_path):
    markers = Markers.unique()
    proof = seed_and_transition(tmp_path, markers)
    assert proof == {"live_readable": True, "deleted_gone": True, "replaced_new": True}
    folder = tmp_path / "recoverpy-witness"
    assert sorted(path.name for path in folder.iterdir()) == ["live.txt", "replaced.txt"]
    live = (folder / "live.txt").read_bytes()
    assert live.index(markers.live) == len(FILLER) + 2  # at the 8 KiB logical boundary
    with pytest.raises(FileExistsError):
        seed_and_transition(tmp_path, markers)  # never reuses an existing folder


def test_oracle_lists_every_occurrence_and_the_first_per_block():
    data = b"..AB..AB" + b"." * 500 + b"AB" + b"." * 1100 + b"ABAB"
    found = occurrences(data, b"AB")
    assert found == [2, 6, 508, 1610, 1612]
    assert occurrences(data, b"ABA") == [1610]
    assert occurrences(b"aaaa", b"aa") == [0, 1, 2]
    assert first_per_block(found, 512) == [2, 1610]
    assert first_per_block([], 512) == []
