"""The CI must never skip a system that a change concerns."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
_spec = importlib.util.spec_from_file_location(
    "ci_scope", ROOT / "scripts" / "qualification" / "ci_scope.py"
)
ci_scope = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci_scope)

LINUX, WINDOWS, MACOS = "ubuntu-24.04", "windows-2025", "macos-15"


def _runners(changed, kind="qualify", full=False):
    linux, others = ci_scope.plan(kind, changed, full=full)
    assert linux
    assert all(entry["os"].startswith("ubuntu") for entry in linux)
    assert not any(entry["os"].startswith("ubuntu") for entry in others)
    return {entry["os"] for entry in linux + others}


@pytest.mark.parametrize(
    ("path", "runners"),
    [
        ("recoverpy/lib/platforms/linux/proof.py", {LINUX}),
        ("docs/v3/LEDGER.md", {LINUX}),
        (".github/workflows/stale.yml", {LINUX}),
        ("recoverpy/lib/platforms/windows/api.py", {LINUX, WINDOWS}),
        ("recoverpy/lib/platforms/darwin/iokit.py", {LINUX, MACOS}),
        ("recoverpy/lib/platforms/posix.py", {LINUX, MACOS}),
        ("recoverpy/lib/search/engine.py", {LINUX, WINDOWS, MACOS}),
        ("recoverpy/lib/platforms/regular.py", {LINUX, WINDOWS, MACOS}),
        ("scripts/qualification/native/bench.py", {LINUX, WINDOWS, MACOS}),
        (".github/workflows/platform.yml", {LINUX, WINDOWS, MACOS}),
        ("uv.lock", {LINUX, WINDOWS, MACOS}),
        ("a-new-folder/file", {LINUX, WINDOWS, MACOS}),
    ],
)
@pytest.mark.parametrize("kind", ["qualify", "package"])
def test_each_change_runs_where_it_matters(kind, path, runners):
    assert _runners([path], kind) == runners
    assert _runners(["docs/x.md", path], kind) == runners


def test_changes_of_several_systems_add_up():
    changed = ["recoverpy/lib/platforms/darwin/wire.py", "recoverpy/lib/platforms/windows/wire.py"]
    assert _runners(changed) == {LINUX, WINDOWS, MACOS}


@pytest.mark.parametrize("kind", ["qualify", "package"])
def test_unknown_changes_run_everywhere_and_full_adds_the_other_architectures(kind):
    assert _runners(None, kind) == {LINUX, WINDOWS, MACOS}
    assert _runners([], kind, full=True) == {
        LINUX, WINDOWS, MACOS, "ubuntu-24.04-arm", "windows-11-arm", "macos-15-intel",
    }


def test_every_system_of_a_run_is_natively_qualified():
    for full in (False, True):
        linux, others = ci_scope.plan("qualify", None, full=full)
        jobs = linux + others
        assert {job["os"] for job in jobs if job["native"]} == {job["os"] for job in jobs}


def test_every_scoped_path_exists():
    for prefix, _systems in ci_scope._SCOPES:
        assert (ROOT / prefix).exists(), prefix


def test_changes_come_from_git_and_an_unusable_base_is_unknown(tmp_path, monkeypatch):
    def git(*args):
        command = ["git", "-c", "user.name=t", "-c", "user.email=t@localhost",
                   "-c", "commit.gpgsign=false", *args]
        return subprocess.run(command, cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    (tmp_path / "old").write_text("same content\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    base = git("rev-parse", "HEAD")
    git("mv", "old", "new")
    git("commit", "-q", "-m", "move")
    assert sorted(ci_scope.changed_since(base)) == ["new", "old"]
    assert ci_scope.changed_since("") is None
    assert ci_scope.changed_since("0" * 40) is None
    moved = git("rev-parse", "HEAD")
    git("checkout", "-q", base)
    assert ci_scope.changed_since(moved) is None  # not an ancestor
