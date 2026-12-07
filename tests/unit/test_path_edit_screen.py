import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from recoverpy.ui.screens.screen_path_edit import PathEditScreen

v2_linux_only = pytest.mark.skipif(
    sys.platform != "linux", reason="v2 Linux-only behaviour, replaced by the v3 route in R05"
)



@v2_linux_only
@pytest.mark.asyncio
async def test_directory_selected_updates_current_selection() -> None:
    screen = PathEditScreen()
    event = SimpleNamespace(path=Path("/tmp"), stop=lambda: None)

    await screen.on_directory_tree_directory_selected(event)  # type: ignore[arg-type]

    assert screen._selected_dir == "/tmp"
    assert "Selected directory: /tmp" == str(screen._selected_dir_label.content)


@pytest.mark.asyncio
async def test_file_selected_keeps_directory_only_and_notifies(mocker) -> None:
    screen = PathEditScreen()
    notify_mock = mocker.patch.object(screen, "notify")
    event = SimpleNamespace(path=Path("/tmp/file.txt"), stop=lambda: None)

    await screen.on_directory_tree_file_selected(event)  # type: ignore[arg-type]

    assert screen._selected_dir == "/"
    notify_mock.assert_called_once_with(
        "Only directories can be selected.", severity="warning"
    )


def test_set_selected_dir_updates_label() -> None:
    screen = PathEditScreen()

    screen.set_selected_dir("/tmp")

    assert screen._selected_dir == "/tmp"
    assert str(screen._selected_dir_label.content) == "Selected directory: /tmp"
