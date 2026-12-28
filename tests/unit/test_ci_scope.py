"""The CI must never skip a system that a change concerns."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "qualification"))

import ci_scope
from ci_scope import PACKAGE, QUALIFY, plan, shipped

LINUX, WINDOWS, MACOS = "ubuntu-24.04", "windows-2025", "macos-15"
EVERY = {LINUX, WINDOWS, MACOS}


def _runners(changed, kind=QUALIFY, **options):
    linux, others = plan(kind, changed, **options)
    assert linux
    assert all(entry["os"].startswith("ubuntu") for entry in linux)
    assert not any(entry["os"].startswith("ubuntu") for entry in others)
    return {entry["os"] for entry in linux + others}


@pytest.mark.parametrize(
    ("path", "qualify", "package"),
    [
        # Cannot depend on the system: the architecture guard checks it.
        ("recoverpy/lib/search/engine.py", {LINUX}, {LINUX}),
        ("recoverpy/ui/app.py", {LINUX}, {LINUX}),
        ("recoverpy/ui/css/app.tcss", {LINUX}, {LINUX}),
        ("recoverpy/cli.py", {LINUX}, {LINUX}),
        # The adapters of one system, of two, of all.
        ("recoverpy/lib/platforms/linux/proof.py", {LINUX}, {LINUX}),
        ("recoverpy/lib/platforms/windows/api.py", {LINUX, WINDOWS}, {LINUX}),
        ("recoverpy/lib/platforms/darwin/iokit.py", {LINUX, MACOS}, {LINUX}),
        ("recoverpy/lib/platforms/posix.py", {LINUX, MACOS}, {LINUX, MACOS}),
        ("recoverpy/lib/platforms/regular.py", EVERY, EVERY),
        ("recoverpy/bootstrap.py", EVERY, EVERY),
        ("tests/unit/platforms/windows/fakes.py", {LINUX, WINDOWS}, {LINUX}),
        ("tests/unit/platforms/test_regular.py", EVERY, {LINUX}),
        ("tests/contract/test_destination.py", EVERY, {LINUX}),
        ("tests/unit/search/test_engine.py", {LINUX}, {LINUX}),
        ("scripts/qualification/native/bench.py", EVERY, {LINUX}),
        ("scripts/qualification/native/windows/attach-vhd.ps1", {LINUX, WINDOWS}, {LINUX}),
        ("scripts/qualification/conpty.py", {LINUX}, {LINUX, WINDOWS}),
        ("scripts/qualification/driver.py", EVERY, EVERY),
        (".github/workflows/platform.yml", EVERY, {LINUX}),
        (".github/workflows/package.yml", {LINUX}, EVERY),
        ("docs/ARCHITECTURE.md", {LINUX}, {LINUX}),
        ("README.md", {LINUX}, {LINUX}),
        ("demo/demo.tape", {LINUX}, {LINUX}),
        ("packaging/aur/PKGBUILD", {LINUX}, {LINUX}),
        # Not classified: every system.
        ("recoverpy/lib/new_zone/module.py", EVERY, EVERY),
        ("recoverpy/lib/platforms/new_adapter.py", EVERY, EVERY),
        ("recoverpy/data.bin", EVERY, EVERY),
        ("a-new-folder/file", EVERY, EVERY),
    ],
)
def test_each_change_runs_where_it_can_behave_differently(path, qualify, package):
    assert _runners([path]) == qualify
    assert _runners(["docs/x.md", path]) == qualify
    assert _runners([path], PACKAGE) == package


def test_changes_of_several_systems_add_up():
    changed = ["recoverpy/lib/platforms/darwin/wire.py", "recoverpy/lib/platforms/windows/wire.py"]
    assert _runners(changed) == EVERY


@pytest.mark.parametrize("kind", [QUALIFY, PACKAGE])
def test_unknown_changes_and_new_dependencies_run_everywhere(kind):
    assert _runners(None, kind) == EVERY
    assert _runners(["uv.lock"], kind, new_dependencies=True) == EVERY
    assert _runners(["uv.lock", "pyproject.toml"], kind) == {LINUX}  # development tools
    assert _runners([], kind, full=True) == EVERY | {
        "ubuntu-24.04-arm", "windows-11-arm", "macos-15-intel",
    }


def test_other_systems_repeat_only_the_tests_of_what_depends_on_them():
    linux, others = plan(QUALIFY, ["recoverpy/bootstrap.py"])
    assert all(entry["tests"] == "" for entry in linux)
    assert len(others) == 2
    for entry in others:
        assert entry["tests"].split() == list(ci_scope.SYSTEM_TESTS)
    for options in ({"full": True}, {"new_dependencies": True}):
        linux, others = plan(QUALIFY, [], **options)
        assert all(entry["tests"] == "" for entry in linux + others)


def test_tests_that_differ_by_system_are_repeated_there():
    """A test that asks which system runs belongs to SYSTEM_TESTS, or is
    listed here with its reason."""
    accepted = {
        "tests/raw_fakes.py",  # helper of the tests below
        "tests/ui/test_results.py",  # one test skipped on Windows
        "tests/unit/application/test_controller.py",  # picks a real destination
        "tests/unit/test_ci_scope.py",
        "tests/architecture/test_architecture_guard.py",  # source samples
    }
    found = {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "tests").rglob("*.py")
        if any(word in path.read_text(encoding="utf-8") for word in ("sys.platform", "os.name"))
    }
    outside = {path for path in found if not path.startswith(ci_scope.SYSTEM_TESTS)}
    assert outside == accepted


@pytest.mark.parametrize("full", [False, True])
def test_every_system_of_a_run_is_natively_qualified(full):
    linux, others = plan(QUALIFY, None, full=full)
    jobs = linux + others
    assert {job["os"] for job in jobs if job["native"]} == {job["os"] for job in jobs}


def test_every_scoped_path_exists():
    for files in ci_scope._FILES.values():
        for prefix, _systems in files:
            assert (ROOT / prefix).exists(), prefix


PYPROJECT = """
[project]
name = "app"
dependencies = ["ui"]
[dependency-groups]
dev = ["lint"]
[tool.ruff]
line-length = 100
[tool.build]
flat = true
"""
LOCK = """
version = 1
[[package]]
name = "app"
dependencies = [{ name = "ui" }]
[package.dev-dependencies]
dev = [{ name = "lint" }]
[[package]]
name = "ui"
version = "1"
dependencies = [{ name = "color" }]
[[package]]
name = "color"
version = "1"
dependencies = [{ name = "ui" }]
[[package]]
name = "lint"
version = "1"
"""


@pytest.mark.parametrize(
    ("before", "after", "changed"),
    [
        ('name = "lint"\nversion = "1"', 'name = "lint"\nversion = "2"', False),
        ("line-length = 100", "line-length = 80", False),
        ('dev = ["lint"]', 'dev = ["lint", "x"]', False),
        ('name = "ui"\nversion = "1"', 'name = "ui"\nversion = "2"', True),
        ('name = "color"\nversion = "1"', 'name = "color"\nversion = "2"', True),
        ('dependencies = ["ui"]', 'dependencies = ["ui>1"]', True),
        ("flat = true", "flat = false", True),
        ("version = 1\n[[", "version = 2\n[[", True),
    ],
)
def test_only_what_users_install_counts_as_a_dependency(before, after, changed):
    assert before in PYPROJECT + LOCK
    new = shipped(PYPROJECT.replace(before, after), LOCK.replace(before, after))
    assert (new != shipped(PYPROJECT, LOCK)) is changed


def test_changes_come_from_git_and_an_unusable_base_is_unknown(tmp_path, monkeypatch):
    def git(*args):
        command = ["git", "-c", "user.name=t", "-c", "user.email=t@localhost",
                   "-c", "commit.gpgsign=false", *args]
        done = subprocess.run(command, cwd=tmp_path, check=True, capture_output=True, text=True)
        return done.stdout.strip()

    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    (tmp_path / "old").write_text("same content\n")
    (tmp_path / "pyproject.toml").write_text(PYPROJECT)
    (tmp_path / "uv.lock").write_text(LOCK)
    git("add", ".")
    git("commit", "-q", "-m", "base")
    base = git("rev-parse", "HEAD")
    git("mv", "old", "new")
    git("commit", "-q", "-m", "move")
    assert sorted(ci_scope.changed_since(base)) == ["new", "old"]
    assert not ci_scope.dependencies_changed(base)
    (tmp_path / "uv.lock").write_text(LOCK.replace('version = "1"', 'version = "2"'))
    git("commit", "-q", "-a", "-m", "bump")
    assert ci_scope.dependencies_changed(base)
    assert ci_scope.changed_since("") is None
    assert ci_scope.changed_since("0" * 40) is None
    moved = git("rev-parse", "HEAD")
    git("checkout", "-q", base)
    assert ci_scope.changed_since(moved) is None  # not an ancestor
