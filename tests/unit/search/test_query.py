import pytest

from recoverpy.lib.search.models import Encoding
from recoverpy.lib.search.query import (
    MAX_QUERY_BYTES,
    MAX_QUERY_LINES,
    QueryError,
    QueryProblem,
    SearchQuery,
    parse_query,
)


@pytest.mark.parametrize(
    ("text", "anchor", "lines"),
    [
        ("  A  ", b"A", ()),
        ("A\r\nB", b"A", (b"A", b"B")),
        ("A\n\nB", b"A", (b"A", b"B")),
        ("A B", b"A", (b"A", b"B")),
        ("é", b"\xc3\xa9", ()),
        ("\n\nfirst\nfirst\n", b"first", (b"first",)),
        ("é", "é".encode(), ()),  # NFD kept as typed, no normalization
    ],
)
def test_historical_line_semantics(text, anchor, lines):
    query = parse_query(text)
    assert query.anchor == anchor
    assert query.lines == lines


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", QueryProblem.EMPTY),
        (" \t\n \r\n", QueryProblem.EMPTY),
        ("A\ud800", QueryProblem.NOT_ENCODABLE),
        ("x" * (MAX_QUERY_BYTES + 1), QueryProblem.TOO_LONG),
        ("é" * (MAX_QUERY_BYTES // 2 + 1), QueryProblem.TOO_LONG),
        ("\n".join(["a"] * (MAX_QUERY_LINES + 1)), QueryProblem.TOO_MANY_LINES),
    ],
)
def test_rejections_are_typed_and_redacted(text, problem):
    with pytest.raises(QueryError) as info:
        parse_query(text)
    assert info.value.problem is problem
    assert str(info.value) == problem.value


def test_non_string_is_a_programming_error():
    with pytest.raises(TypeError):
        parse_query(b"A")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("text", "encoding", "anchor"),
    [
        ("Ré", Encoding.UTF16LE, b"R\x00\xe9\x00"),
        ("Ré", Encoding.UTF16BE, b"\x00R\x00\xe9"),
        ("🚀", Encoding.UTF16LE, "🚀".encode("utf-16-le")),  # surrogate pair, no BOM
        ("Ré€", Encoding.CP1252, b"R\xe9\x80"),
        ("52 65\t63 6f", Encoding.HEX, b"Reco"),
        ("00FF", Encoding.HEX, b"\x00\xff"),
    ],
)
def test_each_encoding_gives_the_exact_bytes_without_bom(text, encoding, anchor):
    query = parse_query(text, encoding)
    assert query.anchor == anchor and query.encoding is encoding
    assert not query.anchor.startswith((b"\xff\xfe", b"\xfe\xff"))


def test_lines_are_split_before_encoding():
    query = parse_query("ab\ncd", Encoding.UTF16LE)
    assert query.lines == (b"a\x00b\x00", b"c\x00d\x00")
    assert parse_query("52\n  \n65", Encoding.HEX).lines == (b"R", b"e")


@pytest.mark.parametrize(
    ("text", "encoding", "problem"),
    [
        ("日本", Encoding.CP1252, QueryProblem.NOT_ENCODABLE),
        ("\ud800", Encoding.UTF16LE, QueryProblem.NOT_ENCODABLE),
        ("5", Encoding.HEX, QueryProblem.NOT_HEX),
        ("zz", Encoding.HEX, QueryProblem.NOT_HEX),
        ("0x41", Encoding.HEX, QueryProblem.NOT_HEX),
        ("٣٣", Encoding.HEX, QueryProblem.NOT_HEX),  # Unicode digits are not hex
    ],
)
def test_encoding_rejections_are_typed(text, encoding, problem):
    with pytest.raises(QueryError) as caught:
        parse_query(text, encoding)
    assert caught.value.problem is problem and str(caught.value) == problem.value


def test_encoding_must_be_an_encoding():
    with pytest.raises(TypeError):
        parse_query("A", "utf-16")  # type: ignore[arg-type]


def test_limits_are_inclusive():
    assert len(parse_query("\n".join(f"l{i}" for i in range(MAX_QUERY_LINES))).lines) == MAX_QUERY_LINES
    assert parse_query("a" * MAX_QUERY_BYTES).anchor == b"a" * MAX_QUERY_BYTES
    # Encoded size counts, not characters: UTF-16 doubles it.
    assert parse_query("a" * (MAX_QUERY_BYTES // 2), Encoding.UTF16LE).anchor
    with pytest.raises(QueryError) as caught:
        parse_query("a" * (MAX_QUERY_BYTES // 2 + 1), Encoding.UTF16LE)
    assert caught.value.problem is QueryProblem.TOO_LONG


@pytest.mark.parametrize("bad", [{"anchor": b""}, {"anchor": "A"}, {"anchor": b"A", "lines": (b"",)},
                                 {"anchor": b"A", "lines": ("A",)}])
def test_a_query_needs_non_empty_bytes(bad):
    with pytest.raises(ValueError):
        SearchQuery(**bad)
