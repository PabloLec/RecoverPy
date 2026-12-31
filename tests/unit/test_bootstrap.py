import sys

import pytest

from recoverpy import bootstrap
from recoverpy.lib.platforms import terminal


class FakeStream:
    def __init__(self, tty: bool, fileno_error: Exception | None = None) -> None:
        self._tty = tty
        self._fileno_error = fileno_error

    def fileno(self) -> int:
        if self._fileno_error is not None:
            raise self._fileno_error
        return 3

    def isatty(self) -> bool:
        return self._tty


TTY = FakeStream(True)
PIPE = FakeStream(False)
CLOSED = FakeStream(True, ValueError("I/O operation on closed file"))


@pytest.mark.parametrize(
    ("platform", "stdin", "stdout", "stderr", "expected"),
    [
        # POSIX drivers draw on stderr, the Windows driver on stdout.
        ("linux", TTY, PIPE, TTY, True),
        ("linux", TTY, TTY, PIPE, False),
        ("darwin", PIPE, TTY, TTY, False),
        ("win32", TTY, TTY, PIPE, True),
        ("win32", TTY, PIPE, TTY, False),
        ("linux", None, TTY, TTY, False),
        ("linux", TTY, TTY, CLOSED, False),
    ],
)
def test_terminal_preflight_checks_the_driver_streams(platform, stdin, stdout, stderr, expected):
    assert terminal.driver_streams_are_terminals(platform, stdin, stdout, stderr) is expected


def test_linux_advice_reports_effective_privilege(monkeypatch):
    monkeypatch.setattr("os.geteuid", lambda: 1000, raising=False)
    advice = bootstrap.environment_advice("linux")
    assert (advice.platform, advice.raw_devices_supported, advice.elevated) == ("linux", True, False)

    monkeypatch.setattr("os.geteuid", lambda: 0, raising=False)
    assert bootstrap.environment_advice("linux").elevated is True


def test_windows_and_unknown_platforms_never_fall_back_to_linux():
    loaded_before = set(sys.modules)
    for platform in ("freebsd14", "cygwin"):
        advice = bootstrap.environment_advice(platform)
        assert advice.raw_devices_supported is False
        assert advice.elevated is None
    windows = bootstrap.environment_advice("win32")
    assert windows.raw_devices_supported is True
    if sys.platform != "win32":
        assert windows.elevated is None  # the token is only read on Windows
    newly_loaded = set(sys.modules) - loaded_before
    assert not any("platforms.linux" in name or "platforms.darwin" in name for name in newly_loaded)


def test_launch_refuses_non_terminal_streams_before_building_the_app(monkeypatch, capsys):
    monkeypatch.setattr(sys, "__stdin__", PIPE)
    built = []
    monkeypatch.setattr("recoverpy.bootstrap.environment_advice", lambda: built.append(1))

    assert bootstrap.launch(debug=False) == bootstrap.TERMINAL_UNAVAILABLE_EXIT_CODE
    assert built == []


def test_build_controller_registers_raw_devices_only_where_supported():
    linux = bootstrap.build_controller("linux")
    other = bootstrap.build_controller("freebsd14")
    try:
        assert "linux-block" in linux._storage.backend_names and linux._saver._topology is not None
        assert other._storage.backend_names == ("image",) and other._saver._topology is None
    finally:
        linux.shutdown()
        other.shutdown()


def test_windows_wiring_registers_the_raw_backend_only_with_the_api():
    controller = bootstrap.build_controller("win32")
    try:
        names = controller._storage.backend_names
        if sys.platform == "win32":
            assert "windows-raw" in names and controller._saver._topology is not None
        else:
            assert names == ("image",) and controller._saver._topology is None
    finally:
        controller.shutdown()


def test_macos_advice_and_wiring_need_the_native_surface(monkeypatch):
    monkeypatch.setattr("os.geteuid", lambda: 501, raising=False)
    advice = bootstrap.environment_advice("darwin")
    assert (advice.platform, advice.raw_devices_supported, advice.elevated) == ("darwin", True, False)
    controller = bootstrap.build_controller("darwin")
    try:
        names = controller._storage.backend_names
        if sys.platform == "darwin":
            assert "darwin-raw" in names and controller._saver._topology is not None
        else:
            assert names == ("image",) and controller._saver._topology is None
    finally:
        controller.shutdown()


class _FakeApp:
    """Stands for the Textual app: logs one event and quits normally."""

    def __init__(self, controller, **_kwargs) -> None:
        self.return_code = None

    def run(self) -> None:
        bootstrap.log.info("app - synthetic event 42")


@pytest.mark.parametrize("debug", [True, False])
def test_debug_log_is_shown_on_stderr_after_exit_never_written(
    debug, monkeypatch, capsys, tmp_path
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(terminal, "driver_streams_are_terminals", lambda *_args: True)
    monkeypatch.setattr("recoverpy.ui.app.RecoverpyApp", _FakeApp)
    try:
        assert bootstrap.launch(debug=debug) == 0
    finally:
        bootstrap.configure(False)

    err = capsys.readouterr().err
    assert ("synthetic event 42" in err) is debug
    assert ("RecoverPy debug log" in err) is debug
    assert list(tmp_path.iterdir()) == []
