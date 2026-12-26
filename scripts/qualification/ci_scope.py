"""Which machines a CI run needs, from the files changed since a proven commit.

    python ci_scope.py qualify --base SHA     # jobs of pytest.yml
    python ci_scope.py package --base SHA     # jobs of package.yml

Prints `linux=[...]`, `others=[...]` and `all=[...]`, JSON lists of matrix
entries for `$GITHUB_OUTPUT`. macOS and Windows minutes are expensive: a change that
belongs to one system runs there and on Linux only. Anything not listed below
is shared code and runs on the three systems, and so does an unknown base.

The base is the last commit whose run succeeded, not the previous push: the
changes of a failed or cancelled run stay in scope until a run proves them.
`--full` asks for every Python version and both architectures.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Iterable

LINUX, WINDOWS, MACOS = "linux", "windows", "macos"
ALL = frozenset({LINUX, WINDOWS, MACOS})
Entry = dict[str, object]

# First match wins. Linux is always added: it is the cheap first filter.
_SCOPES: tuple[tuple[str, frozenset[str]], ...] = (
    ("docs/", frozenset()),
    ("README.md", frozenset()),
    ("CHANGELOG.md", frozenset()),
    (".github/workflows/pytest.yml", ALL),
    (".github/workflows/platform.yml", ALL),
    (".github/workflows/package.yml", ALL),
    (".github/", frozenset()),
    ("recoverpy/lib/platforms/linux/", frozenset({LINUX})),
    ("tests/unit/platforms/linux/", frozenset({LINUX})),
    ("scripts/qualification/native/linux_storage.py", frozenset({LINUX})),
    ("recoverpy/lib/platforms/windows/", frozenset({WINDOWS})),
    ("tests/unit/platforms/windows/", frozenset({WINDOWS})),
    ("scripts/qualification/native/windows/", frozenset({WINDOWS})),
    ("scripts/qualification/conpty.py", frozenset({WINDOWS})),
    ("recoverpy/lib/platforms/darwin/", frozenset({MACOS})),
    ("tests/unit/platforms/darwin/", frozenset({MACOS})),
    ("scripts/qualification/native/inode64_symbols.c", frozenset({MACOS})),
    ("recoverpy/lib/platforms/posix.py", frozenset({LINUX, MACOS})),
    ("scripts/qualification/posix_pty.py", frozenset({LINUX, MACOS})),
)


def _job(system: str, runner: str, python: str, **options: object) -> tuple[str, Entry]:
    return system, {"os": runner, "python-version": python, **options}


# `native`: SDK layouts and raw reads on fixtures. `performance`: diagnostic.
_QUALIFY = (
    _job(LINUX, "ubuntu-24.04", "3.11", native=False, performance=False),
    _job(LINUX, "ubuntu-24.04", "3.14", native=True, performance=False),
    _job(WINDOWS, "windows-2025", "3.14", native=True, performance=False),
    _job(MACOS, "macos-15", "3.14", native=True, performance=False),
)
_QUALIFY_FULL = (
    _job(LINUX, "ubuntu-24.04", "3.11", native=False, performance=False),
    _job(LINUX, "ubuntu-24.04", "3.12", native=False, performance=False),
    _job(LINUX, "ubuntu-24.04", "3.13", native=False, performance=False),
    _job(LINUX, "ubuntu-24.04", "3.14", native=True, performance=True),
    _job(LINUX, "ubuntu-24.04-arm", "3.13", native=True, performance=False),
    _job(WINDOWS, "windows-2025", "3.11", native=False, performance=False),
    _job(WINDOWS, "windows-2025", "3.14", native=True, performance=True),
    _job(WINDOWS, "windows-11-arm", "3.13", native=True, performance=False),
    _job(MACOS, "macos-15", "3.11", native=False, performance=False),
    _job(MACOS, "macos-15", "3.14", native=True, performance=True),
    _job(MACOS, "macos-15-intel", "3.13", native=True, performance=False),
)
_PACKAGE = (
    _job(LINUX, "ubuntu-24.04", "3.14", artifact="wheel"),
    _job(LINUX, "ubuntu-24.04", "3.12", artifact="sdist"),
    _job(WINDOWS, "windows-2025", "3.14", artifact="wheel"),
    _job(MACOS, "macos-15", "3.14", artifact="wheel"),
)
_PACKAGE_FULL = (
    *(
        _job(system, runner, python, artifact=artifact)
        for system, runner in ((LINUX, "ubuntu-24.04"), (WINDOWS, "windows-2025"), (MACOS, "macos-15"))
        for python, artifact in (("3.11", "wheel"), ("3.14", "wheel"), ("3.12", "sdist"))
    ),
    _job(LINUX, "ubuntu-24.04-arm", "3.13", artifact="wheel"),
    _job(WINDOWS, "windows-11-arm", "3.13", artifact="wheel"),
    _job(MACOS, "macos-15-intel", "3.13", artifact="wheel"),
)
_PLANS = {"qualify": (_QUALIFY, _QUALIFY_FULL), "package": (_PACKAGE, _PACKAGE_FULL)}


def systems_of(path: str) -> frozenset[str]:
    return next((systems for prefix, systems in _SCOPES if path.startswith(prefix)), ALL)


def plan(kind: str, changed: Iterable[str] | None, *, full: bool) -> tuple[list[Entry], list[Entry]]:
    """Matrix entries for Linux and for the other systems; `changed` is None
    when the changes are not known."""
    reduced, complete = _PLANS[kind]
    systems = {LINUX}
    if full or changed is None:
        systems |= ALL
    else:
        systems = systems.union(*(systems_of(path) for path in changed))
    jobs = [(system, entry) for system, entry in (complete if full else reduced) if system in systems]
    return (
        [entry for system, entry in jobs if system == LINUX],
        [entry for system, entry in jobs if system != LINUX],
    )


def changed_since(base: str) -> list[str] | None:
    """Files changed between `base` and HEAD; None if `base` is unusable."""
    if not base:
        return None
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", base, "HEAD"], check=False, capture_output=True
    )
    if ancestor.returncode:
        return None
    # Without rename detection, a moved file counts for its old place too.
    listing = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD"],
        check=True, capture_output=True,
    ).stdout
    return [name.decode("utf-8", "surrogateescape") for name in listing.split(b"\0") if name]


def main() -> int:
    parser = argparse.ArgumentParser(description="Choose the machines of a CI run.")
    parser.add_argument("kind", choices=sorted(_PLANS))
    parser.add_argument("--base", default="", help="last proven commit, empty if unknown")
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    linux, others = plan(args.kind, changed_since(args.base), full=args.full)
    print(f"linux={json.dumps(linux)}")
    print(f"others={json.dumps(others)}")
    print(f"all={json.dumps(linux + others)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
