import random

import pytest

from recoverpy.lib.search.models import Hit, ScanSettings
from recoverpy.lib.search.query import SearchQuery, parse_query
from recoverpy.lib.search.scanner import scan_grouped
from recoverpy.lib.storage.errors import StorageError
from recoverpy.lib.storage.geometry import MAX_LOGICAL_READ


def oracle(data, needle, block, before, after, cap, lines=()):
    """Independent reference: every byte start, first eligible hit per block."""
    accepted = {}
    window = 8 * block
    for start in range(len(data)):
        if data[start : start + len(needle)] != needle:
            continue
        index = start // block
        if index in accepted:
            continue
        a = start // window * window
        proximity = data[a : min(len(data), a + 2 * window)]
        if any(line not in proximity for line in lines):
            continue
        x = max(0, start - before)
        z = min(len(data), start + after, x + min(cap, before + after))
        accepted[index] = Hit(start, index, x, data[x:z])
    return list(accepted.values())


def run(data, query, block, settings, commits=None):
    commits = [] if commits is None else commits
    return list(
        scan_grouped(
            lambda offset, length: data[offset : offset + length],
            len(data),
            query,
            block,
            settings,
            checkpoint=lambda: None,
            commit=commits.append,
        )
    )


def test_matches_the_byte_oracle_on_random_sources():
    rng = random.Random(27471)
    for case in range(4000):
        data = bytes(rng.randrange(4) for _ in range(rng.randrange(0, 200)))
        needle = bytes(rng.randrange(4) for _ in range(rng.randrange(1, 30)))
        if data and rng.random() < 0.5:
            a = rng.randrange(len(data))
            needle = data[a : a + rng.randrange(1, 30)]
        block = rng.choice((1, 2, 3, 7, 8, 16, 32, 63, 512))
        settings = ScanSettings(
            chunk_size=rng.randrange(1, 80),
            preview_before=rng.randrange(0, 40),
            preview_after=rng.randrange(0, 40),
            preview_cap=rng.randrange(0, 80),
        )
        extra = [bytes(rng.randrange(4) for _ in range(rng.randrange(1, 13))) for _ in range(rng.randrange(0, 3))]
        lines = tuple(dict.fromkeys([needle, *extra])) if extra else ()
        query = SearchQuery(needle, lines)
        commits = []
        got = run(data, query, block, settings, commits)
        cap = settings.preview_cap
        expected = oracle(
            data, needle, block, settings.preview_before, settings.preview_after, cap, lines
        )
        assert got == expected, case
        assert commits == [
            min(p + settings.chunk_size, len(data)) for p in range(0, len(data), settings.chunk_size)
        ]


def test_multiline_uses_bytes_not_lossy_text():
    settings = ScanSettings(chunk_size=64)
    # "ab" separated by an invalid byte must not validate (old v2 false positive).
    data = b"ANCHOR--a\xffb" + b"." * 100
    assert run(data, parse_query("ANCHOR\nab"), 4, settings) == []
    assert "ab" in b"a\xffb".decode("utf-8", "ignore")
    data = b"XXB---A" + b"." * 50
    hits = run(data, parse_query("A\nB"), 4, settings)
    assert [h.offset for h in hits] == [6]  # order free inside the window


def test_utf8_anchor_split_across_a_block_boundary_is_found():
    data = b"." * 511 + "é".encode() + b"." * 600
    hits = run(data, parse_query("é"), 512, ScanSettings(chunk_size=100))
    assert [(h.offset, h.block_index) for h in hits] == [(511, 0)]


def test_one_hit_per_block_first_match_and_tail():
    data = b"A.A." + b"." * 4 + b"..A"
    hits = run(data, parse_query("A"), 4, ScanSettings(chunk_size=3, preview_before=1, preview_after=2, preview_cap=3))
    assert [(h.offset, h.block_index) for h in hits] == [(0, 0), (10, 2)]
    assert hits[-1].preview == data[9:11]  # clipped at the end of the source


def test_no_hit_and_empty_source():
    assert run(b"", parse_query("A"), 512, ScanSettings()) == []
    assert run(b"." * 5000, parse_query("A"), 512, ScanSettings(chunk_size=1000)) == []


def test_pending_hit_is_not_committed_before_resume():
    commits = []
    hits = scan_grouped(
        lambda offset, length: b"A" * length, 100, parse_query("A"), 8,
        ScanSettings(chunk_size=20, preview_before=1, preview_after=1, preview_cap=2),
        checkpoint=lambda: None, commit=commits.append,
    )
    assert next(hits).offset == 0 and commits == []
    hits.close()
    assert commits == []


def test_high_offsets_beyond_4_gib():
    size = (5 << 30) + 10
    marker = (4 << 30) + 3

    zeros = {}

    def read(offset, length):
        if not offset <= marker < offset + length:
            # Shared immutable zero buffer: no 4 GiB of allocations.
            return zeros.setdefault(length, bytes(length))
        chunk = bytearray(length)
        chunk[marker - offset : marker - offset + 6] = b"MARKER"
        return bytes(chunk)

    found = []
    gen = scan_grouped(
        read, size, parse_query("MARKER"), 4096, ScanSettings(chunk_size=16 << 20),
        checkpoint=lambda: None, commit=lambda _: None,
    )
    for hit in gen:
        found.append(hit)
        break
    gen.close()
    assert found and found[0].offset == marker and found[0].block_index == marker // 4096


def test_short_window_is_an_error_not_a_silent_skip():
    gen = scan_grouped(
        lambda offset, length: b"A" * (length - 1), 100, parse_query("A"), 8, ScanSettings(),
        checkpoint=lambda: None, commit=lambda _: None,
    )
    with pytest.raises(StorageError):
        next(gen)


def test_checkpoint_can_stop_between_windows():
    class Stop(Exception):
        pass

    calls = []

    def checkpoint():
        calls.append(1)
        if len(calls) == 2:
            raise Stop

    gen = scan_grouped(
        lambda offset, length: b"." * length, 100, parse_query("A"), 8, ScanSettings(chunk_size=10),
        checkpoint=checkpoint, commit=lambda _: None,
    )
    with pytest.raises(Stop):
        list(gen)


def test_a_scan_window_above_the_read_budget_is_refused_before_its_io():
    # Proximity groups of 8 blocks of 4 MiB need more than 64 MiB at once
    # from the second chunk on.
    calls = []

    def read(offset, length):
        if length > MAX_LOGICAL_READ:
            raise AssertionError(f"read of {length} bytes requested")
        calls.append((offset, length))
        return bytes(length)

    with pytest.raises(StorageError) as info:
        list(scan_grouped(read, 1 << 30, parse_query("first\nsecond"), 4 << 20, ScanSettings(),
                          checkpoint=lambda: None, commit=lambda end: None))
    assert info.value.detail == "scan window budget" and calls  # refused mid-scan


@pytest.mark.parametrize(("size", "block"), [(-1, 512), (1.0, 512), (10, 0), (10, -512), (10, 512.0)])
def test_impossible_sizes_are_programming_errors(size, block):
    with pytest.raises(ValueError):
        list(scan_grouped(lambda offset, length: b"", size, parse_query("a"), block, ScanSettings(),
                          checkpoint=lambda: None, commit=lambda end: None))
