"""Search query parsing (reference §16.5).

Historical semantics, kept on purpose: the text is stripped globally and split
with `str.splitlines` (Unicode separators included); empty lines add nothing.
The first non-empty line is the anchor searched byte for byte (no
normalization). Every non-empty line must also be present, as bytes, in the
proximity window of the hit; order and distance are free. On request, each
letter may also have its other case (`needle.py`).

Each line is turned into bytes with the encoding the user chose (§6.3):
UTF-8 by default, UTF-16 LE/BE or Windows-1252 on request, without byte
order mark; or written as hexadecimal bytes. Nothing is guessed: a disk has
no single encoding. A UTF-16 match may start at any offset, odd included.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from recoverpy.lib.search.models import Encoding, Hit
from recoverpy.lib.search.needle import CaselessNeedle, Needle

MAX_QUERY_BYTES = 64 << 10
MAX_QUERY_LINES = 256


class QueryProblem(Enum):
    EMPTY = "Enter the text to search for."
    TOO_LONG = "The search text is too long (64 KiB maximum)."
    TOO_MANY_LINES = "The search text has too many lines (256 maximum)."
    NOT_ENCODABLE = "The search text contains characters that this encoding cannot represent."
    NOT_HEX = "Write bytes as pairs of hexadecimal digits, for example: 52 65 63 6F."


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
    encoding: Encoding = Encoding.UTF8
    # The same, as they are searched; None when case matters.
    caseless: tuple[CaselessNeedle, ...] | None = None

    def __post_init__(self) -> None:
        if type(self.anchor) is not bytes or not self.anchor:
            raise ValueError("anchor")
        if any(type(line) is not bytes or not line for line in self.lines):
            raise ValueError("lines")

    @property
    def anchor_needle(self) -> Needle:
        return self.anchor if self.caseless is None else self.caseless[0]

    @property
    def line_needles(self) -> tuple[Needle, ...]:
        """One per line of a multi-line query, else none."""
        return self.lines if self.caseless is None or not self.lines else self.caseless

    def matched(self, hit: Hit) -> bytes:
        """The bytes of `hit` that match the anchor, as far as its preview goes."""
        if self.caseless is None:
            return self.anchor
        at = hit.offset - hit.preview_offset
        return hit.preview[at : at + len(self.anchor)]

    @property
    def multiline(self) -> bool:
        return bool(self.lines)

    @property
    def max_line_length(self) -> int:
        return max((len(line) for line in self.lines), default=len(self.anchor))


def _hex(line: str) -> bytes:
    digits = "".join(line.split())
    if len(digits) % 2 or not all(c in "0123456789abcdefABCDEF" for c in digits):
        raise QueryError(QueryProblem.NOT_HEX)
    return bytes.fromhex(digits)


def _encode(line: str, encoding: Encoding) -> bytes:
    if encoding is Encoding.HEX:
        return _hex(line)
    try:
        return line.encode(encoding.codec)
    except UnicodeEncodeError:
        raise QueryError(QueryProblem.NOT_ENCODABLE) from None


def parse_query(
    text: str, encoding: Encoding = Encoding.UTF8, *, ignore_case: bool = False
) -> SearchQuery:
    """`ignore_case` has no meaning for hexadecimal bytes, and no effect."""
    if type(text) is not str:
        raise TypeError("query text must be str")
    if type(encoding) is not Encoding:
        raise TypeError("encoding")
    # Bound the raw text before any allocation proportional to it.
    if len(text) > MAX_QUERY_BYTES:
        raise QueryError(QueryProblem.TOO_LONG)
    lines = text.strip().splitlines()
    if len(lines) > MAX_QUERY_LINES:
        raise QueryError(QueryProblem.TOO_MANY_LINES)
    encoded = [_encode(line, encoding) for line in lines if line]
    encoded = [line for line in encoded if line]  # a hex line of blanks only
    if not encoded:
        raise QueryError(QueryProblem.EMPTY)
    if sum(len(line) for line in encoded) > MAX_QUERY_BYTES:
        raise QueryError(QueryProblem.TOO_LONG)
    distinct = tuple(dict.fromkeys(encoded))
    caseless = None
    if ignore_case and encoding is not Encoding.HEX:
        caseless = tuple(
            CaselessNeedle(line, encoding.codec) for line in dict.fromkeys(filter(None, lines))
        )
    return SearchQuery(
        anchor=encoded[0],
        lines=distinct if len(encoded) > 1 else (),
        encoding=encoding,
        caseless=caseless,
    )
