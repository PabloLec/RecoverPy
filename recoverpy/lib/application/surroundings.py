"""The blocks around one that seem to belong to the same text file.

A deleted file has no name nor size left. What its bytes still tell: a file is
written in consecutive blocks when there is room, and the end of its last block
is filled with zeros. From a block of text, the others are followed in both
directions until a block that is empty or is not text; a block that ends with
zeros is the last of its file. This is a proposal: two files that touch look
like one, and the pieces of a fragmented file are not found.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from recoverpy.lib.application.models import Surroundings
from recoverpy.lib.storage.errors import ErrorKind, StorageError
from recoverpy.lib.text.text_processing import UTF8, TextForm, printable_ratio

# Share of readable letters in a block of text. In UTF-8, low enough for text read
# with the wrong encoding (one letter in five wrong), far above the 0.5 that bytes
# drawn at random reach. In the other encodings almost any byte is a letter: random
# or compressed data reaches 0.93, and text stays above 0.99.
_TEXT_RATIO = 0.8
_TEXT_RATIO_ELSEWHERE = 0.95
_TELLING_BYTES = 64  # fewer may be read both as UTF-8 and as UTF-16
_FIRST_WINDOW = 8  # blocks: most files are small
_LARGEST_WINDOW_BYTES = 256 << 10


@dataclass(frozen=True, slots=True)
class BlockReader:
    """`read(first, count)` returns the bytes of blocks of `size` bytes; the
    last one of the source may be shorter."""

    read: Callable[[int, int], bytes]
    size: int
    count: int


def find_surroundings(
    reader: BlockReader, index: int, data: bytes, form: TextForm, max_blocks: int
) -> Surroundings:
    """Follow the text around block `index`, whose bytes are `data`."""
    before = after = _Run()
    if _is_text(data, form, index * reader.size):
        before = _follow(reader, form, index, -1, (max_blocks - 1) // 2)
        if not _ends_file(data, form):
            after = _follow(reader, form, index, 1, max_blocks - 1 - len(before.blocks))
    return Surroundings(
        index - len(before.blocks),
        (*reversed(before.blocks), data, *after.blocks),
        before.limited or after.limited,
        before.unreadable or after.unreadable,
    )


@dataclass(frozen=True, slots=True)
class _Run:
    """Blocks followed in one direction, the nearest first."""

    blocks: tuple[bytes, ...] = ()
    limited: bool = False
    unreadable: bool = False


def _follow(reader: BlockReader, form: TextForm, index: int, step: int, max_blocks: int) -> _Run:
    found: list[bytes] = []
    window, largest = _FIRST_WINDOW, max(1, _LARGEST_WINDOW_BYTES // reader.size)
    position = index + step
    while 0 <= position < reader.count:
        count = min(window, largest, reader.count - position if step > 0 else position + 1)
        first = position if step > 0 else position - count + 1
        try:
            data = reader.read(first, count)
        except StorageError as error:
            if error.kind is not ErrorKind.READ_ERROR:
                raise
            if count == 1:
                return _Run(tuple(found), unreadable=True)
            largest = 1  # up to the block that fails, one by one
            continue
        for number in range(count)[::step]:
            block = data[number * reader.size : (number + 1) * reader.size]
            last = _ends_file(block, form)
            if not _is_text(block, form, (first + number) * reader.size) or (last and step < 0):
                return _Run(tuple(found))
            if len(found) >= max_blocks:
                return _Run(tuple(found), limited=True)
            found.append(block)
            if last:
                return _Run(tuple(found))
        position += step * count
        window *= 2
    return _Run(tuple(found))


def _ends_file(block: bytes, form: TextForm) -> bool:
    return block.endswith(bytes(form.unit))


def _is_text(block: bytes, form: TextForm, offset: int) -> bool:
    end = len(block.rstrip(b"\0"))
    if end == 0:
        return False
    # The zero that ends the last letter of a two-byte encoding is not padding.
    end += (form.lead(offset) - end) % form.unit
    # A letter may be cut between two blocks: its end is not an error here.
    start = 0
    if form.codec == "utf-8":
        while start < min(3, end) and block[start] & 0xC0 == 0x80:
            start += 1
    if start == end:
        return True
    ratio = printable_ratio(block[start:end], form, offset + start)
    if form.codec == "utf-8":
        return ratio >= _TEXT_RATIO
    return ratio >= _TEXT_RATIO_ELSEWHERE and not _is_utf8_instead(block[:end], form)


def _is_utf8_instead(data: bytes, form: TextForm) -> bool:
    """Two letters of a UTF-8 file make a Chinese one in UTF-16."""
    return (
        form.unit == 2
        and len(data) >= _TELLING_BYTES
        and printable_ratio(data, UTF8) >= _TEXT_RATIO
    )
