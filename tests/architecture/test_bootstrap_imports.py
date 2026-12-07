"""Import neutrality of the package, CLI and bootstrap (reference §25.4, R02).

Each check runs in a fresh interpreter with a meta path finder that refuses
native and UI modules, so the result does not depend on what earlier tests
already imported.
"""

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

BLOCKED = ("fcntl", "termios", "ctypes", "msvcrt", "winreg", "textual", "rich")

_GUARD = textwrap.dedent(
    """
    import sys
    from importlib.abc import MetaPathFinder

    BLOCKED = {blocked!r}
    # Modules the interpreter itself loaded before any project code (Windows
    # startup imports winreg, for instance) are not attributed to RecoverPy.
    PRELOADED = {{m for m in sys.modules if m.partition(".")[0] in BLOCKED}}

    class Refuse(MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            if name.partition(".")[0] in BLOCKED:
                raise ImportError("blocked by test: " + name)
            return None

    sys.meta_path.insert(0, Refuse())
    """
)


def _run_guarded(code: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    script = _GUARD.format(blocked=set(BLOCKED)) + textwrap.dedent(code)
    return subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=cwd,
        timeout=60,
        check=False,
    )


def test_import_package_and_cli_loads_no_native_or_ui_module(tmp_path):
    result = _run_guarded(
        """
        import recoverpy, recoverpy.cli, recoverpy.__main__, recoverpy.log.logger
        loaded = sorted(m for m in sys.modules if m.partition(".")[0] in BLOCKED and m not in PRELOADED)
        assert not loaded, loaded
        print("ok")
        """,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


@pytest.mark.parametrize("flag", ["--help", "--version"])
def test_help_and_version_need_no_ui_backend_or_write(tmp_path, flag):
    result = _run_guarded(
        f"""
        from recoverpy import cli
        try:
            cli.main([{flag!r}])
        except SystemExit as exit_:
            code = exit_.code
        else:
            code = "no exit"
        loaded = sorted(m for m in sys.modules if m.partition(".")[0] in BLOCKED and m not in PRELOADED)
        assert not loaded, loaded
        assert "recoverpy.bootstrap" not in sys.modules
        raise SystemExit(code)
        """,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "recoverpy" in result.stdout
    assert list(tmp_path.iterdir()) == []


def test_invalid_argument_exits_with_usage_error(tmp_path):
    result = _run_guarded(
        """
        from recoverpy import cli
        cli.main(["--no-such-option"])
        """,
        tmp_path,
    )
    assert result.returncode == 2
    assert "usage: recoverpy" in result.stderr


def test_module_entry_point_matches_cli_help(tmp_path):
    module = subprocess.run(
        [sys.executable, "-m", "recoverpy", "--help"],
        capture_output=True, text=True, cwd=tmp_path, timeout=60, check=False,
    )
    direct = subprocess.run(
        [sys.executable, "-c", "from recoverpy.cli import main; raise SystemExit(main(['--help']))"],
        capture_output=True, text=True, cwd=tmp_path, timeout=60, check=False,
    )
    assert module.returncode == direct.returncode == 0
    assert module.stdout == direct.stdout


def test_interactive_launch_without_terminal_fails_fast(tmp_path):
    # Redirected streams: the TUI must not start, no source is touched.
    result = subprocess.run(
        [sys.executable, "-m", "recoverpy"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=60,
        check=False,
    )
    assert result.returncode == 2
    assert "interactive terminal" in result.stderr
    assert list(tmp_path.iterdir()) == []
