"""Pure export rules: rendering and output names (§15.7, §16.5).

- Text export is an interpretation, not an exact copy. Consecutive blocks are
  read as one text, with the encoding they were found with (UTF-8 by
  default): a line or a letter cut between two blocks is whole again. Invalid
  bytes are dropped, as are the zeros that fill the end of the last block. A
  line break separates blocks that do not follow each other. The file is
  written in UTF-8.
- Binary export writes the exact bytes of a contiguous selection, without
  separator or padding; a non-contiguous selection is refused (no silent
  concatenation presented as a recovered file).
- Output names are generated (timestamp + random suffix) and always valid on
  every supported OS; the user picks a directory, never a raw file name.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Iterator, Sequence
from datetime import datetime
from itertools import pairwise

from recoverpy.lib.export.contracts import is_portable_basename
from recoverpy.lib.export.models import ExportFormat, SelectedBlock

NAME_PREFIX = "recoverpy-"


class ExportRefused(ValueError):
    """The request cannot be exported as asked (message is user-safe)."""


def render(blocks: Sequence[SelectedBlock], export_format: ExportFormat) -> bytes:
    if not blocks:
        raise ExportRefused("Nothing is selected.")
    ordered = sorted(blocks, key=lambda block: block.offset)
    if export_format is ExportFormat.TEXT:
        text = "\n".join(filter(None, map(_text, _pieces(ordered))))
        if not text:
            raise ExportRefused("The selection holds no text: save the exact bytes.")
        return text.encode("utf-8")
    if any(a.end != b.offset for a, b in pairwise(ordered)):
        raise ExportRefused("A binary export needs contiguous blocks.")
    return b"".join(block.data for block in ordered)


def _pieces(ordered: Sequence[SelectedBlock]) -> Iterator[list[SelectedBlock]]:
    """Blocks that follow each other and are read with the same encoding."""
    piece = [ordered[0]]
    for before, block in pairwise(ordered):
        if block.offset != before.end or block.form != before.form:
            yield piece
            piece = []
        piece.append(block)
    yield piece


def _text(piece: list[SelectedBlock]) -> str:
    data = b"".join(block.data for block in piece)
    return piece[0].form.decode(data, piece[0].offset, "ignore")[1].rstrip("\0")


def output_name(export_format: ExportFormat, now: datetime, token: str | None = None) -> str:
    suffix = token if token is not None else secrets.token_hex(4)
    if not re.fullmatch(r"[0-9a-f]{8}", suffix):
        raise ValueError("token")
    name = f"{NAME_PREFIX}{now:%Y%m%d-%H%M%S}-{suffix}.{export_format.extension}"
    assert is_portable_basename(name)
    return name
