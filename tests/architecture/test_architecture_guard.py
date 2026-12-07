"""Architecture guard (reference §32.6) and the documented transition debt."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "qualification" / "architecture_guard_v3.py"
DEBT = ROOT / "docs" / "v3" / "ARCHITECTURE_DEBT.md"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", *args], capture_output=True, text=True, timeout=120, check=False
    )


def test_guard_selftest_rejects_every_mutation():
    for flags in ((), ("-O",)):
        result = _run(*flags, str(GUARD), "--selftest")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "44 rejected mutations" in result.stdout


def _findings() -> set[str]:
    result = _run(str(GUARD), str(ROOT))
    lines = [line for line in result.stdout.splitlines() if not line.endswith(" issues")]
    return {re.sub(r":\d+: ", ": ", line) for line in lines}


def _documented_debt() -> set[str]:
    text = DEBT.read_text(encoding="utf-8")
    block = re.search(r"```text\n(.*?)```", text, re.S)
    assert block is not None, "debt list block missing"
    return {line for line in block.group(1).splitlines() if line.strip()}


def test_checkout_findings_match_documented_transition_debt():
    findings, debt = _findings(), _documented_debt()
    assert sorted(findings - debt) == [], "new architecture violations"
    assert sorted(debt - findings) == [], "resolved debt still listed: remove it"
