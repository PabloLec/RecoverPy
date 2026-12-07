"""Pure export rules: rendering, output names and destination policy (§15.7, §16.5).

- Text export keeps the historical interpretation: each block decoded as
  UTF-8 with invalid bytes dropped, blocks in offset order joined by LF,
  written as strict UTF-8. It is an interpretation, not an exact copy.
- Binary export writes the exact bytes of a contiguous selection, without
  separator or padding; a non-contiguous selection is refused (no silent
  concatenation presented as a recovered file).
- Output names are generated (timestamp + random suffix) and always valid on
  every supported OS; the user picks a directory, never a raw file name.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Sequence
from datetime import datetime
from itertools import pairwise

from recoverpy.lib.export.contracts import is_portable_basename
from recoverpy.lib.export.models import DestinationVerdict, ExportFormat, SelectedBlock
from recoverpy.lib.storage.models import SourceKind

NAME_PREFIX = "recoverpy-"


class ExportRefused(ValueError):
    """The request cannot be exported as asked (message is user-safe)."""


def render(blocks: Sequence[SelectedBlock], export_format: ExportFormat) -> bytes:
    if not blocks:
        raise ExportRefused("Nothing is selected.")
    ordered = sorted(blocks, key=lambda block: block.offset)
    if export_format is ExportFormat.TEXT:
        text = "\n".join(block.data.decode("utf-8", "ignore") for block in ordered)
        return text.encode("utf-8")
    if any(a.end != b.offset for a, b in pairwise(ordered)):
        raise ExportRefused("A binary export needs contiguous blocks.")
    return b"".join(block.data for block in ordered)


def output_name(export_format: ExportFormat, now: datetime, token: str | None = None) -> str:
    suffix = token if token is not None else secrets.token_hex(4)
    if not re.fullmatch(r"[0-9a-f]{8}", suffix):
        raise ValueError("token")
    name = f"{NAME_PREFIX}{now:%Y%m%d-%H%M%S}-{suffix}.{export_format.extension}"
    assert is_portable_basename(name)
    return name


def destination_verdict(source_kind: SourceKind) -> DestinationVerdict:
    """Topology policy. An image is an ordinary file: writing a new, distinct
    file anywhere (same filesystem included) cannot modify it. A raw source
    has no topology proof yet: the user must confirm the destination."""
    if source_kind is SourceKind.IMAGE:
        return DestinationVerdict.ALLOWED
    return DestinationVerdict.CONFIRM
