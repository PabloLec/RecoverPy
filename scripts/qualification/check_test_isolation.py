"""Check that the test suite does not depend on test order (dev-only).

Runs every collected test node in its own fresh pytest process, then the whole
suite in reversed and in a seeded shuffled order. Any failure means a test
relies on state left behind by another one.

Usage: uv run --no-sync python scripts/qualification/check_test_isolation.py
       [--seed N] [--skip-individual] [pytest selection args...]
"""

from __future__ import annotations

import argparse
import random
import subprocess
import sys


def _pytest(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _collect(selection: list[str]) -> list[str]:
    result = _pytest("--collect-only", "-m", "not native_device", *selection)
    if result.returncode != 0:
        sys.exit(f"collection failed:\n{result.stdout}\n{result.stderr}")
    return [line for line in result.stdout.splitlines() if "::" in line]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261207)
    parser.add_argument("--skip-individual", action="store_true")
    args, selection = parser.parse_known_args()

    nodes = _collect(selection)
    if not nodes:
        sys.exit("no test collected")
    print(f"{len(nodes)} tests collected")

    failures: list[str] = []
    if not args.skip_individual:
        for node in nodes:
            if _pytest(node).returncode != 0:
                failures.append(f"isolated: {node}")
                print(f"FAIL isolated {node}")

    shuffled = nodes[:]
    random.Random(args.seed).shuffle(shuffled)
    for label, order in (("reversed", nodes[::-1]), (f"shuffled seed={args.seed}", shuffled)):
        result = _pytest(*order)
        if result.returncode != 0:
            failures.append(label)
            print(f"FAIL {label}\n{result.stdout[-3000:]}")

    if failures:
        print(f"{len(failures)} order-dependence failure(s)")
        return 1
    print("all isolation checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
