import pytest

from recoverpy import cli


def test_version_flag_prints_package_version(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.startswith("recoverpy ")


def test_too_old_python_is_refused_without_starting_anything(monkeypatch, capsys):
    monkeypatch.setattr(cli, "MIN_PYTHON", (99, 0))
    launched = []
    monkeypatch.setattr(
        "recoverpy.bootstrap.launch", lambda **kwargs: launched.append(kwargs) or 0
    )

    assert cli.main([]) == 2
    assert launched == []
    assert "Python 3.11" in capsys.readouterr().err


def test_debug_flag_is_forwarded_to_bootstrap(monkeypatch):
    calls = []
    monkeypatch.setattr("recoverpy.bootstrap.launch", lambda **kwargs: calls.append(kwargs) or 7)

    assert cli.main(["--debug"]) == 7
    assert calls == [{"debug": True, "source": None}]


def test_source_is_forwarded_to_bootstrap(monkeypatch):
    calls = []
    monkeypatch.setattr("recoverpy.bootstrap.launch", lambda **kwargs: calls.append(kwargs) or 0)

    assert cli.main(["--source", "disk.img"]) == 0
    assert calls == [{"debug": False, "source": "disk.img"}]
