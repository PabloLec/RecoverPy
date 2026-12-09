"""Markdown report of the last `mutmut run` (reference §28).

    uv run --group mutation python scripts/qualification/mutation_report.py

Counts the mutants by outcome, then shows the diff of every mutant that no
test noticed (survived) or that hung (timeout), grouped by function.
"""

from __future__ import annotations

import importlib
from collections import Counter, defaultdict
from typing import Any

# mutmut has no public API for this: these functions back its own `results`
# and `show` commands (one process instead of one per mutant). The version
# is pinned by uv.lock; mutmut is only installed with `--group mutation`.
_MUTMUT: Any = importlib.import_module("mutmut.__main__")

SHOWN = ("survived", "timeout")


def outcomes() -> dict[str, tuple[str, Any]]:
    """Mutant name -> (outcome, source path)."""
    found: dict[str, tuple[str, Any]] = {}
    for path in _MUTMUT.walk_mutatable_files():
        data = _MUTMUT.SourceFileMutationData(path=path)
        data.load()
        for name, code in data.exit_code_by_key.items():
            found[name] = (_MUTMUT.status_by_exit_code[code], path)
    return found


def diff(name: str, path: Any) -> str:
    lines = _MUTMUT.get_diff_for_mutant(name, path=path).splitlines()
    return "\n".join(line for line in lines if line[:1] in "-+" and line[:3] not in ("---", "+++"))


def main() -> int:
    results = outcomes()
    counts = Counter(outcome for outcome, _ in results.values())
    total = len(results)
    print("### Mutation testing\n")
    print(f"{total} mutants: " + ", ".join(f"{n} {o}" for o, n in counts.most_common()) + ".\n")
    by_function: dict[str, list[str]] = defaultdict(list)
    for name, (outcome, _) in sorted(results.items()):
        if outcome in SHOWN:
            by_function[name.rsplit("__mutmut_", 1)[0]].append(name)
    if not by_function:
        print("Every mutant was killed.")
        return 0
    for function, names in by_function.items():
        print(f"<details><summary>{function} ({len(names)})</summary>\n")
        for name in names:
            outcome, path = results[name]
            print(f"`{name.rsplit('__mutmut_', 1)[1]}` {outcome}\n")
            print(f"```diff\n{diff(name, path)}\n```\n")
        print("</details>\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
