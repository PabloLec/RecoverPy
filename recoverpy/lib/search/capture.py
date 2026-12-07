"""Historical capture vs current bytes (reference §30.4).

A hit preview is what the scan read at that time. When the block is read
again later, only the absolute byte ranges known on both sides are compared:
no re-read, no decode and no guess outside the intersection.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from recoverpy.lib.search.models import Hit


class CaptureRelation(Enum):
    NOT_OBSERVED = "not observed"
    CHANGED = "changed"
    PARTIAL_EQUAL = "partially equal"
    FULL_EQUAL = "equal"


@dataclass(frozen=True, slots=True)
class Capture:
    start: int
    data: bytes

    @property
    def end(self) -> int:
        return self.start + len(self.data)


def compare(old: Capture, new: Capture) -> CaptureRelation:
    a, z = max(old.start, new.start), min(old.end, new.end)
    if a >= z:
        return CaptureRelation.NOT_OBSERVED
    if old.data[a - old.start : z - old.start] != new.data[a - new.start : z - new.start]:
        return CaptureRelation.CHANGED
    if a == old.start and z == old.end:
        return CaptureRelation.FULL_EQUAL
    return CaptureRelation.PARTIAL_EQUAL


@dataclass(frozen=True, slots=True)
class HitComparison:
    anchor: CaptureRelation
    context: CaptureRelation


def compare_hit(hit: Hit, anchor: bytes, current: Capture) -> HitComparison:
    """Compare the anchor and the historical preview of `hit` to `current`."""
    recorded = Capture(hit.preview_offset, hit.preview)
    anchor_capture = Capture(hit.offset, anchor)
    if compare(anchor_capture, recorded) is CaptureRelation.CHANGED:
        raise ValueError("inconsistent hit record")
    return HitComparison(compare(anchor_capture, current), compare(recorded, current))
