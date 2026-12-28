"""What screens need from the application, without importing it (no cycle)."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Protocol, cast

from textual.dom import DOMNode

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.search.models import Hit


class Host(Protocol):
    controller: Controller
    trail: tuple[str, ...]  # the source, then the searched text
    searched: re.Pattern[str] | None  # its first line as displayed, to highlight it
    save_folder: str | None  # the last one chosen
    places: Callable[[], list[str]]  # shortcut folders; may block

    async def open_result(self, hit: Hit) -> None: ...

    async def open_save(self) -> None: ...


def host(node: DOMNode) -> Host:
    return cast(Host, node.app)


_UNSET = object()


def sync_bindings(node: DOMNode, *state: object) -> None:
    """Refresh the footer bindings only when `state` changed.

    Snapshots arrive every few tens of milliseconds; refreshing the bindings
    rebuilds the footer, so it must follow state changes, not ticks.
    """
    if getattr(node, "_binding_state", _UNSET) != state:
        node._binding_state = state  # type: ignore[attr-defined]
        node.refresh_bindings()
