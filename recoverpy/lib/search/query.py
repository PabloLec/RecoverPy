"""Search query parsing (reference §16.5).

Historical semantics, kept on purpose: the text is stripped globally and split
with `str.splitlines` (Unicode separators included); empty lines add nothing.
The first non-empty line is the anchor searched byte for byte (UTF-8, no case
folding, no normalization). Every non-empty line must also be present, as
bytes, in the proximity window of the hit; order and distance are free.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

MAX_QUERY_BYTES = 64 << 10
MAX_QUERY_LINES = 256


class QueryProblem(Enum):
    EMPTY = "Enter the text to search for."
    TOO_LONG = "The search text is too long (64 KiB maximum)."
    TOO_MANY_LINES = "The search text has too many lines (256 maximum)."
    NOT_ENCODABLE = "The search text contains characters that cannot be encoded."


class QueryError(ValueError):
    """Rejected query; the message never contains the query itself."""

    def __init__(self, problem: QueryProblem) -> None:
        self.problem = problem
        super().__init__(problem.value)


@dataclass(frozen=True, slots=True)
class SearchQuery:
    anchor: bytes
    # Every distinct non-empty line, anchor included; empty for one line.
    lines: tuple[bytes, ...] = ()

    def __post_init__(self) -> None:
        if type(self.anchor) is not bytes or not self.anchor:
            raise ValueError("anchor")
        if any(type(line) is not bytes or not line for line in self.lines):
            raise ValueError("lines")

    @property
    def multiline(self) -> bool:
        return bool(self.lines)

    @property
    def max_line_length(self) -> int:
        return max((len(line) for line in self.lines), default=len(self.anchor))


def parse_query(text: str) -> SearchQuery:
    if type(text) is not str:
        raise TypeError("query text must be str")
    # Bound the raw text before any allocation proportional to it.
    if len(text) > MAX_QUERY_BYTES:
        raise QueryError(QueryProblem.TOO_LONG)
    lines = text.strip().splitlines()
    if len(lines) > MAX_QUERY_LINES:
        raise QueryError(QueryProblem.TOO_MANY_LINES)
    try:
        encoded = [line.encode("utf-8") for line in lines if line]
    except UnicodeEncodeError:
        raise QueryError(QueryProblem.NOT_ENCODABLE) from None
    if not encoded:
        raise QueryError(QueryProblem.EMPTY)
    if sum(len(line) for line in encoded) > MAX_QUERY_BYTES:
        raise QueryError(QueryProblem.TOO_LONG)
    distinct = tuple(dict.fromkeys(encoded))
    return SearchQuery(anchor=encoded[0], lines=distinct if len(encoded) > 1 else ())
