"""The image route, as an ordinary user walks it (gates G5 and G7).

Open an image file, search it, preview the last hit, add it to the
selection and save it: the saved file must hold the exact bytes of the
block, and the image must be left untouched. The package smoke test and
the native bench both run this same scenario.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from driver import AppDriver, expect

from recoverpy.lib.export.models import SaveKind

BLOCK = 512


@dataclass(frozen=True)
class MarkedImage:
    """An image file filled with dots, with markers at known offsets."""

    path: Path
    data: bytes
    marker_offsets: tuple[int, ...]

    @classmethod
    def create(cls, path: Path, *, blocks: int, markers: dict[int, bytes]) -> MarkedImage:
        data = bytearray(b"." * (BLOCK * blocks))
        for offset, marker in markers.items():
            data[offset : offset + len(marker)] = marker
        path.write_bytes(bytes(data))
        return cls(path, bytes(data), tuple(sorted(markers)))

    @property
    def marked_blocks(self) -> list[int]:
        return [offset // BLOCK for offset in self.marker_offsets]

    def block(self, index: int) -> bytes:
        return self.data[index * BLOCK : (index + 1) * BLOCK]

    def unchanged(self) -> bool:
        current = hashlib.sha256(self.path.read_bytes()).digest()
        return current == hashlib.sha256(self.data).digest()


def check_image_route(platform: str, image: MarkedImage, query: str, folder: Path) -> None:
    """Find every marker of `image`, then save the block of the last one."""
    with AppDriver.for_platform(platform) as app:
        app.open_image(image.path)
        hits = app.search(query)
        expect([hit.block_index for hit in hits] == image.marked_blocks, "hits")
        last_block = app.preview(hits[-1])
        expect(last_block == image.block(image.marked_blocks[-1]), "preview bytes")
        app.select()
        outcome = app.save(folder)
        expect(outcome.kind is SaveKind.SAVED, f"save: {outcome.kind}")
        expect(Path(str(outcome.path)).read_bytes() == last_block, "saved bytes")
    expect(image.unchanged(), "the image was modified")
