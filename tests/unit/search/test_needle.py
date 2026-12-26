"""Searching without case, compared with every spelling listed one by one."""

import random
from itertools import product

import pytest

from recoverpy.lib.search.capture import Capture, CaptureRelation, compare_hit
from recoverpy.lib.search.models import Encoding, Hit, ScanSettings
from recoverpy.lib.search.needle import CaselessNeedle, Window
from recoverpy.lib.search.query import parse_query
from recoverpy.lib.search.scanner import scan_grouped
from recoverpy.lib.search.tolerant import Coverage, scan_tolerant

# Letters whose two cases have the same number of bytes, written by hand.
CASES = {"a": "aA", "b": "bB", "é": "éÉ", "д": "дД", "р": "рР", "-": "-", " ": " "}


def spellings(text, codec):
    return {"".join(letters).encode(codec) for letters in product(*(CASES[c] for c in text))}


def first(data, needles, start, end):
    for at in range(start, end + 1):
        if any(data.startswith(needle, at) and at + len(needle) <= end for needle in needles):
            return at
    return -1


@pytest.mark.parametrize("codec", ["utf-8", "utf-16-le", "utf-16-be", "cp1252"])
def test_finds_every_spelling_and_nothing_else(codec):
    rng = random.Random(9126)
    letters = "abé- " if codec == "cp1252" else "abéдр- "
    alphabet = "".join(CASES[c] for c in letters)
    for _ in range(1500):
        text = "".join(rng.choice(letters) for _ in range(rng.randrange(1, 7)))
        data = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 40))).encode(codec)
        data = data[rng.randrange(3) :] + bytes(rng.randrange(256) for _ in range(rng.randrange(4)))
        typed = "".join(rng.choice(CASES[c]) for c in text)
        needle = CaselessNeedle(typed, codec)
        assert len(needle) == len(typed.encode(codec))
        start = rng.randrange(len(data) + 1)
        end = rng.randrange(start, len(data) + 1)
        expected = first(data, spellings(text, codec), start, end)
        assert Window(data).find(needle, start, end) == expected, (typed, data, start, end)


def test_a_letter_whose_other_case_has_another_length_matches_as_typed():
    for text, other in (("straße", "STRASSE"), ("ı", "I"), ("K", "k"), ("ÿ", "Ÿ")):
        needle = CaselessNeedle(text, "utf-8")
        if len(other.encode()) != len(text.encode()):
            assert Window(other.encode()).find(needle) == -1
        assert Window(b".." + text.encode()).find(needle) == 2


def test_a_lookalike_in_lower_case_bytes_is_not_a_match():
    # 0x41 becomes 0x61 in ASCII lower case, also as half of a UTF-16 letter.
    needle = CaselessNeedle("abc\u6161", "utf-16-le")
    assert Window("abc\u4141".encode("utf-16-le")).find(needle) == -1
    assert Window("ABC\u6161".encode("utf-16-le")).find(needle) == 0


def test_special_characters_are_not_an_expression():
    needle = CaselessNeedle("a.*[b]\\", "utf-8")
    assert Window(b"axx[b]\\ A.*[B]\\").find(needle) == 8


def _scan(data, query, settings, tolerant):
    def read(offset, length):
        return data[offset : offset + length]

    options = {"checkpoint": lambda: None, "commit": lambda _: None}
    if tolerant:
        return list(
            scan_tolerant(
                read, len(data), query, 16, settings, unit=1, coverage=Coverage(),
                confirm=lambda _: None, **options,
            )
        )
    return list(scan_grouped(read, len(data), query, 16, settings, **options))


@pytest.mark.parametrize("tolerant", [False, True])
def test_both_scans_find_the_first_spelling_of_each_block(tolerant):
    rng = random.Random(552)
    for _ in range(600):
        data = "".join(rng.choice("aAbBéÉ-") for _ in range(rng.randrange(0, 150))).encode()
        text = "".join(rng.choice("abé") for _ in range(rng.randrange(1, 6)))
        settings = ScanSettings(rng.randrange(1, 60), rng.randrange(20), rng.randrange(20), 30)
        wanted = spellings(text, "utf-8")
        expected = {}
        for at in range(len(data)):
            if any(data.startswith(needle, at) for needle in wanted):
                expected.setdefault(at // 16, at)
        hits = _scan(data, parse_query(text, ignore_case=True), settings, tolerant)
        assert [hit.offset for hit in hits] == list(expected.values())


def test_every_line_of_a_query_ignores_case():
    query = parse_query("Host\n\nport=É", ignore_case=True)
    data = b"PORT=\xc3\xa9 " + b"." * 20 + b"hOST"
    assert [hit.offset for hit in _scan(data, query, ScanSettings(), False)] == [28]
    assert _scan(b"HOST port=e", query, ScanSettings(), False) == []


def test_case_matters_unless_asked_and_never_for_hexadecimal_bytes():
    assert parse_query("abc").caseless is None
    assert parse_query("61 62", Encoding.HEX, ignore_case=True).caseless is None
    assert _scan(b"ABC", parse_query("abc"), ScanSettings(), False) == []


def test_the_bytes_compared_later_are_those_found_not_those_typed():
    query = parse_query("secret", ignore_case=True)
    hit = Hit(offset=4, block_index=0, preview_offset=2, preview=b"= SeCrEt!")
    assert query.matched(hit) == b"SeCrEt"
    assert parse_query("SeCrEt").matched(hit) == b"SeCrEt"
    same = compare_hit(hit, query.matched(hit), Capture(0, b".." + hit.preview))
    assert same.anchor is CaptureRelation.FULL_EQUAL
    short = Hit(offset=4, block_index=0, preview_offset=2, preview=b"= SeC")
    assert query.matched(short) == b"SeC"
