"""What the user reads around a result: one block, or the whole text around it.

Runs on the preview worker, which only serves the latest request.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from threading import Event

from recoverpy.lib.application.models import Preview, Surroundings
from recoverpy.lib.application.surroundings import BlockReader, find_surroundings
from recoverpy.lib.search.capture import Capture, compare_hit
from recoverpy.lib.search.engine import ScanCancelled
from recoverpy.lib.search.models import Hit
from recoverpy.lib.storage.session import ROLE_PREVIEW, OpenedSource
from recoverpy.lib.text.text_processing import TextForm


@dataclass(frozen=True, slots=True)
class PreviewRequest:
    source: OpenedSource
    block_index: int
    hit: Hit | None
    anchor: bytes | None
    form: TextForm


@dataclass(frozen=True, slots=True)
class SurroundingsRequest:
    source: OpenedSource
    preview: Preview
    max_blocks: int


# Reads asked by the user: one worker, and only the latest request matters.
Request = PreviewRequest | SurroundingsRequest
Answer = Preview | Surroundings


def answer(request: Request, stop: Event) -> Answer:
    def cancel_check() -> None:
        if stop.is_set():
            raise ScanCancelled

    if isinstance(request, PreviewRequest):
        return _read_preview(request, cancel_check)
    return _read_surroundings(request, cancel_check)


def _read_surroundings(
    request: SurroundingsRequest, cancel_check: Callable[[], None]
) -> Surroundings:
    source, preview = request.source, request.preview
    size = source.info.display_block_size

    def read(first: int, count: int) -> bytes:
        cancel_check()
        return source.read_at(first * size, count * size, cancel_check, role=ROLE_PREVIEW)

    return find_surroundings(
        BlockReader(read, size, source.info.block_count()),
        preview.block_index,
        preview.data,
        preview.form,
        request.max_blocks,
    )


def _read_preview(request: PreviewRequest, cancel_check: Callable[[], None]) -> Preview:
    info = request.source.info
    offset = request.block_index * info.display_block_size
    data = request.source.read_at(
        offset, info.display_block_size, cancel_check, role=ROLE_PREVIEW
    )
    comparison = None
    if request.hit is not None and request.anchor is not None:
        comparison = compare_hit(request.hit, request.anchor, Capture(offset, data))
    return Preview(
        ticket=0,
        session_id=info.session_id,
        source_id=info.source_id,
        block_index=request.block_index,
        offset=offset,
        data=data,
        comparison=comparison,
        form=request.form,
    )
