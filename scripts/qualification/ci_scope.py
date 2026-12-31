"""Which machines a CI run needs, from the files changed since a proven commit.

    python ci_scope.py qualify --base SHA     # jobs of pytest.yml
    python ci_scope.py package --base SHA     # jobs of package.yml

Prints `linux=[...]`, `others=[...]` and `all=[...]`, JSON lists of matrix
entries for `$GITHUB_OUTPUT`.

Linux always runs everything. macOS and Windows, which cost ten times and
twice as much, run only what can behave differently there. The architecture
guard says what that is: code outside `platforms` and the composition root
cannot depend on the system, and a shared adapter concerns the systems whose
adapters use it. The adapters of every system are also type-checked and tested
against fake systems on Linux. An unknown file concerns every system.

The base is the last commit whose run succeeded, not the previous push: the
changes of a failed or cancelled run stay in scope until a run proves them.
`--full` asks for every test, Python version and architecture.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import tomllib
from collections.abc import Iterable
from pathlib import PurePosixPath
from typing import Any

from architecture_guard import OS_GROUPS, module_name, systems_using

LINUX, WINDOWS, MACOS = "linux", "windows", "darwin"  # the groups of the guard
ALL = OS_GROUPS
NONE: frozenset[str] = frozenset()
Entry = dict[str, object]

QUALIFY, PACKAGE = "qualify", "package"
DEPENDENCY_FILES = frozenset({"pyproject.toml", "uv.lock"})
# Development tools: they run on Linux only, whatever their version.
DEVELOPMENT_TOOLS = ("ruff", "pyright", "pytest", "coverage", "mutmut")

# Tests of what depends on the system: the only ones macOS and Windows repeat.
SYSTEM_TESTS = (
    "tests/unit/platforms",
    "tests/contract",
    "tests/unit/test_bootstrap.py",
    "tests/architecture/test_bootstrap_imports.py",
)

# Files outside the product, by prefix; the first match wins.
_COMMON = (
    ("docs/", NONE),
    ("demo/", NONE),
    ("packaging/", NONE),
    ("scripts/ui_preview.py", NONE),
    ("scripts/check.sh", NONE),
    ("scripts/release.py", NONE),
    ("scripts/qualification/architecture_guard.py", NONE),
    ("scripts/qualification/check_test_isolation.py", NONE),
    ("scripts/qualification/ci_scope.py", NONE),
    ("scripts/qualification/mutation_report.py", NONE),
    ("scripts/qualification/perf_bench.py", NONE),
)
_TESTS = (
    ("tests/unit/platforms/linux/", frozenset({LINUX})),
    ("tests/unit/platforms/windows/", frozenset({WINDOWS})),
    ("tests/unit/platforms/darwin/", frozenset({MACOS})),
    *((path, ALL) for path in SYSTEM_TESTS),
    ("tests/raw_fakes.py", ALL),
    ("tests/", NONE),
)
_NATIVE = "scripts/qualification/native/"
_TERMINAL_SMOKE = tuple(
    f"scripts/qualification/{name}.py"
    for name in ("artifact_smoke", "terminal_smoke", "terminals", "conpty", "posix_pty")
)
_FILES = {
    QUALIFY: (
        *_COMMON,
        *_TESTS,
        (".github/workflows/platform.yml", ALL),
        (".github/", NONE),
        *((path, NONE) for path in _TERMINAL_SMOKE),
        (_NATIVE + "linux_storage.py", frozenset({LINUX})),
        (_NATIVE + "windows/", frozenset({WINDOWS})),
        (_NATIVE + "inode64_symbols.c", frozenset({MACOS})),
    ),
    PACKAGE: (
        *_COMMON,
        ("tests/", NONE),
        (".github/workflows/package.yml", ALL),
        (".github/", NONE),
        ("scripts/qualification/conpty.py", frozenset({WINDOWS})),
        ("scripts/qualification/posix_pty.py", frozenset({LINUX, MACOS})),
        (_NATIVE, NONE),
    ),
}


def systems_of(path: str, kind: str) -> frozenset[str]:
    """The systems on which a change of `path` must be proven."""
    if "/" not in path and path.endswith(".md"):
        return NONE
    if path.startswith("recoverpy/ui/"):
        return NONE  # its style sheets too
    if path.startswith("recoverpy/") and path.endswith(".py"):
        module = module_name(path)
        # Installing and starting the package does not exercise the adapter
        # of a system: the native bench does.
        if kind == PACKAGE and PurePosixPath(path).parent.parent.name == "platforms":
            return NONE
        return systems_using(module)
    return next((systems for prefix, systems in _FILES[kind] if path.startswith(prefix)), ALL)


# --------------------------------------------------------------------- machines
def _job(system: str, runner: str, python: str, **options: object) -> tuple[str, Entry]:
    return system, {"os": runner, "python-version": python, **options}


# `native`: SDK layouts and raw reads on fixtures. `performance`: diagnostic.
_MACHINES = {
    QUALIFY: (
        _job(LINUX, "ubuntu-24.04", "3.11", native=False, performance=False),
        _job(LINUX, "ubuntu-24.04", "3.14", native=True, performance=False),
        _job(WINDOWS, "windows-2025", "3.14", native=True, performance=False),
        _job(MACOS, "macos-15", "3.14", native=True, performance=False),
    ),
    PACKAGE: (
        _job(LINUX, "ubuntu-24.04", "3.14", artifact="wheel"),
        _job(LINUX, "ubuntu-24.04", "3.12", artifact="sdist"),
        _job(WINDOWS, "windows-2025", "3.14", artifact="wheel"),
        _job(MACOS, "macos-15", "3.14", artifact="wheel"),
    ),
}
_MAIN_RUNNERS = ((LINUX, "ubuntu-24.04"), (WINDOWS, "windows-2025"), (MACOS, "macos-15"))
_OTHER_ARCHITECTURES = (
    (LINUX, "ubuntu-24.04-arm"), (WINDOWS, "windows-11-arm"), (MACOS, "macos-15-intel"),
)
_ALL_MACHINES = {
    QUALIFY: (
        _job(LINUX, "ubuntu-24.04", "3.12", native=False, performance=False),
        _job(LINUX, "ubuntu-24.04", "3.13", native=False, performance=False),
        *(_job(*main, "3.11", native=False, performance=False) for main in _MAIN_RUNNERS),
        *(_job(*main, "3.14", native=True, performance=True) for main in _MAIN_RUNNERS),
        *(_job(*other, "3.13", native=True, performance=False) for other in _OTHER_ARCHITECTURES),
    ),
    PACKAGE: (
        *(
            _job(*main, python, artifact=artifact)
            for main in _MAIN_RUNNERS
            for python, artifact in (("3.11", "wheel"), ("3.14", "wheel"), ("3.12", "sdist"))
        ),
        *(_job(*other, "3.13", artifact="wheel") for other in _OTHER_ARCHITECTURES),
    ),
}


def plan(
    kind: str, changed: Iterable[str] | None, *, new_dependencies: bool = False, full: bool = False
) -> tuple[list[Entry], list[Entry]]:
    """Matrix entries for Linux and for the other systems. `changed` is None
    when the changes are not known; `new_dependencies` tells that what users
    install changed, which can break any test on any system."""
    everything = full or new_dependencies or changed is None
    systems = {LINUX}
    if everything:
        systems |= ALL
    else:
        systems = systems.union(
            *(systems_of(path, kind) for path in changed or () if path not in DEPENDENCY_FILES)
        )
    linux: list[Entry] = []
    others: list[Entry] = []
    for system, machine in (_ALL_MACHINES if full else _MACHINES)[kind]:
        if system not in systems:
            continue
        entry = dict(machine)
        if kind == QUALIFY:
            entry["tests"] = "" if everything or system == LINUX else " ".join(SYSTEM_TESTS)
        (linux if system == LINUX else others).append(entry)
    return linux, others


# ----------------------------------------------------------------- dependencies
def shipped(pyproject: str, lock: str) -> object:
    """What decides the installed product: the project definition without its
    development tools, and the locked packages it needs, directly or not."""
    project: dict[str, Any] = tomllib.loads(pyproject)
    project.pop("dependency-groups", None)
    tools = project.get("tool", {})
    for tool in DEVELOPMENT_TOOLS:
        tools.pop(tool, None)
    locked = tomllib.loads(lock)
    packages: dict[str, list[dict[str, Any]]] = {}
    for package in locked.pop("package", []):
        packages.setdefault(package["name"], []).append(package)
    needed: set[str] = set()
    todo = [project["project"]["name"]]
    while todo:
        name = todo.pop()
        if name not in needed:
            needed.add(name)
            for package in packages.get(name, []):
                todo += [dependency["name"] for dependency in package.get("dependencies", [])]
    own = project["project"]["name"]
    return project, locked, {name: packages.get(name) for name in needed - {own}}


# -------------------------------------------------------------------------- git
def _git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def changed_since(base: str) -> list[str] | None:
    """Files changed between `base` and HEAD; None if `base` is unusable."""
    try:
        if not base:
            return None
        _git("merge-base", "--is-ancestor", base, "HEAD")
    except subprocess.CalledProcessError:
        return None
    # Without rename detection, a moved file counts for its old place too.
    listing = _git("diff", "--name-only", "--no-renames", "-z", base, "HEAD")
    return [name.decode("utf-8", "surrogateescape") for name in listing.split(b"\0") if name]


def dependencies_changed(base: str) -> bool:
    before, after = (
        shipped(*(_git("show", f"{commit}:{name}").decode() for name in ("pyproject.toml", "uv.lock")))
        for commit in (base, "HEAD")
    )
    return before != after


def main() -> int:
    parser = argparse.ArgumentParser(description="Choose the machines of a CI run.")
    parser.add_argument("kind", choices=(QUALIFY, PACKAGE))
    parser.add_argument("--base", default="", help="last proven commit, empty if unknown")
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    changed = changed_since(args.base)
    new_dependencies = (
        changed is not None
        and not DEPENDENCY_FILES.isdisjoint(changed)
        and dependencies_changed(args.base)
    )
    linux, others = plan(args.kind, changed, new_dependencies=new_dependencies, full=args.full)
    print(f"linux={json.dumps(linux)}")
    print(f"others={json.dumps(others)}")
    print(f"all={json.dumps(linux + others)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
