import pytest

from recoverpy.lib.search.query import (
    MAX_QUERY_BYTES,
    MAX_QUERY_LINES,
    QueryError,
    QueryProblem,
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
