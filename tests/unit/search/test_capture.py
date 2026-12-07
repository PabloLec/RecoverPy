import random

import pytest

from recoverpy.lib.search.capture import (
    Capture,
    CaptureRelation,
    HitComparison,
    compare,
    compare_hit,
)
from recoverpy.lib.search.models import Hit

R = CaptureRelation


def oracle(old, new):
    ref = {old.start + i: b for i, b in enumerate(old.data)}
    now = {new.start + i: b for i, b in enumerate(new.data)}
    overlap = set(ref) & set(now)
    if not overlap:
        return R.NOT_OBSERVED
    if any(ref[i] != now[i] for i in overlap):
        return R.CHANGED
    return R.FULL_EQUAL if overlap == set(ref) else R.PARTIAL_EQUAL


def test_matches_the_per_byte_oracle():
    rng = random.Random(301827)
    for _ in range(5000):
        size = rng.randrange(1, 100)
        initial = rng.randbytes(size)
        current = bytearray(initial)
        for _ in range(rng.randrange(6)):
            current[rng.randrange(size)] = rng.randrange(256)
        a = rng.randrange(size + 1)
        z = rng.randrange(a, size + 1)
        b = rng.randrange(size + 1)
        e = rng.randrange(b, size + 1)
        old, new = Capture(a, initial[a:z]), Capture(b, bytes(current[b:e]))
        assert compare(old, new) is oracle(old, new)


def test_hit_comparison_cases():
    hit = Hit(2, 0, 1, b"xABCy")
    assert compare_hit(hit, b"ABC", Capture(0, b"0xAB")) == HitComparison(R.PARTIAL_EQUAL, R.PARTIAL_EQUAL)
    assert compare_hit(hit, b"ABC", Capture(1, b"zABCy")) == HitComparison(R.FULL_EQUAL, R.CHANGED)
    assert compare_hit(hit, b"ABC", Capture(6, b"zz")) == HitComparison(R.NOT_OBSERVED, R.NOT_OBSERVED)
    with pytest.raises(ValueError):
        compare_hit(Hit(2, 0, 1, b"xQQQy"), b"ABC", Capture(0, b""))
