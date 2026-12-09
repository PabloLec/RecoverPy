"""Display forms of recovered bytes and untrusted names (reference §16.5, §20.4)."""

import random

import pytest

from recoverpy.lib.text.text_processing import (
    UNREADABLE,
    TextForm,
    printable_block,
    printable_label,
    printable_line,
    printable_ratio,
)


def test_bytes_around_binary_data_never_look_contiguous():
    # v2 rendered b"a\xffb" and b"a\x00b" as "ab" (reference §16.5 table).
    assert printable_line(b"a\xffb") == "a\ufffdb"
    assert printable_line(b"a\x00b") == f"a{UNREADABLE}b"
    assert printable_line(b"a\x1b[31mb") == f"a{UNREADABLE}[31mb"


def test_line_breaks_become_spaces_in_a_line_and_stay_in_a_block():
    assert printable_line(b"a\r\nb\nc") == "a b c"
    assert printable_block(b"a\r\nb\tc\rd") == f"a\nb    c{UNREADABLE}d"


def test_multibyte_text_is_kept_and_a_cut_character_is_shown():
    assert printable_line("é漢".encode()) == "é漢"
    assert printable_line("é".encode()[:1]) == "\ufffd"


def test_no_control_or_bidi_character_survives_any_input():
    rng = random.Random(20261208)
    for _ in range(2000):
        data = bytes(rng.randrange(256) for _ in range(rng.randrange(64)))
        data += rng.choice(["\u202e", "\u2028", "\x9b", "\x07"]).encode()
        for text in (printable_line(data), printable_block(data).replace("\n", "")):
            assert all(char.isprintable() for char in text)
        assert 0.0 <= printable_ratio(data) <= 1.0


def test_ratio_counts_invalid_bytes_and_controls_as_unreadable():
    assert printable_ratio(b"") == 0.0
    assert printable_ratio(b"text\n") == 1.0
    assert printable_ratio(b"ab\x00\xff") == 0.5


def test_labels_keep_text_and_escape_everything_that_could_mislead():
    assert printable_label("Clé USB [bold]x[/] 漢") == "Clé USB [bold]x[/] 漢"
    assert printable_label("C:\\Users\\me") == "C:\\Users\\me"
    assert printable_label("a\nb\x1b[2Jc") == "a\\x0ab\\x1b[2Jc"
    assert printable_label("evil\u202etxt.exe") == "evil\\u202etxt.exe"
    assert printable_label("bad\udcff") == "bad\\udcff"
    assert printable_label("\U000e0001") == "\\U000e0001"


def test_utf16_is_read_on_the_parity_of_the_match():
    text = "Récupéré".encode("utf-16-le")
    data = b"\x00" + text + b"\x00"  # the match starts at an odd offset
    form = TextForm("utf-16-le", 2).aligned_to(101)  # hit at offset 101
    # Data starting at offset 100: one byte before the first code unit.
    assert printable_line(data, form, 100) == UNREADABLE + "Récupéré" + "�"
    assert printable_block(data[1:], form, 101).startswith("Récupéré")
    # The other parity reads garbage: the parity is what makes it text.
    assert "Récupéré" not in printable_line(data, TextForm("utf-16-le", 2), 100)


def test_other_codecs_and_invalid_forms():
    assert printable_line(b"R\xe9\x80", TextForm("cp1252")) == "Ré€"
    assert printable_line(b"\x00R\x00\xe9", TextForm("utf-16-be", 2)) == "Ré"
    assert printable_ratio(b"\x00R\x00\xe9", TextForm("utf-16-be", 2)) == 1.0
    for bad in (("latin-1", 1, 0), ("utf-8", 3, 0), ("utf-16-le", 2, 2)):
        with pytest.raises(ValueError):
            TextForm(*bad)
