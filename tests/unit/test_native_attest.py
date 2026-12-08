"""The attestation guards of the native fixture bench reject unsafe transcripts."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts" / "qualification" / "native"))

import attest


def test_malformed_or_ambiguous_attachments_are_rejected(tmp_path, capsys):
    fixture = tmp_path / "fixture.img"
    fixture.write_bytes(b"\0" * 512)
    attest.selftest(fixture)
    assert "rejected" in capsys.readouterr().out
