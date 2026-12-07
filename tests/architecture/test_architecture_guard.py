"""Architecture guard (reference §32.6): strict, no accepted debt."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "qualification" / "architecture_guard_v3.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", *args], capture_output=True, text=True, timeout=120, check=False
    )


def test_guard_selftest_rejects_every_mutation():
    for flags in ((), ("-O",)):
        result = _run(*flags, str(GUARD), "--selftest")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "44 rejected mutations" in result.stdout


def test_checkout_has_no_architecture_violation():
    result = _run(str(GUARD), str(ROOT))
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.rstrip().endswith(" 0 issues"), result.stdout
