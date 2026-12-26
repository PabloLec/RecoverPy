"""List of discovered sources (storage descriptors, no handle)."""

from __future__ import annotations

from typing import Any

from textual.content import Content
from textual.message import Message
from textual.widgets import Label, ListView

from recoverpy.lib.storage.models import AccessState, MountState, SourceDescriptor
from recoverpy.lib.text.text_processing import printable_label
from recoverpy.ui.widgets.live_label import LiveLabel
from recoverpy.ui.widgets.rounded import RoundRow

_NAME_WIDTH_RANGE = (6, 24)
_FS_WIDTH = 8
_SIZE_WIDTH = 9
_KIND_WIDTH = 9
_SIZE_UNITS = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")


def format_size(size_bytes: int | None) -> str:
    """Human readable binary size, or an em dash when unknown."""
    if size_bytes is None or size_bytes <= 0:
        return "—"
    size = float(size_bytes)
    for unit in _SIZE_UNITS:
        if size < 1024 or unit == _SIZE_UNITS[-1]:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return "—"  # pragma: no cover - loop always returns


def _fit(text: str, width: int) -> str:
    if len(text) <= width:
        return text.ljust(width)
    return text[: max(width - 1, 0)] + "…"


def name_width(sources: tuple[SourceDescriptor, ...]) -> int:
    low, high = _NAME_WIDTH_RANGE
    longest = max(
        (len(printable_label(source.label)) for source in sources), default=low
    )
    return min(max(longest, low), high)


def columns_header(width: int) -> str:
    return "  ".join(
        (
            "DEVICE".ljust(width),
            "SIZE".rjust(_SIZE_WIDTH),
            "TYPE".ljust(_KIND_WIDTH),
            "FORMAT".ljust(_FS_WIDTH),
            "STATE",
        )
    )


def _state(source: SourceDescriptor) -> tuple[str, str]:
    """What the user must know before choosing this source, if anything."""
    if source.mount_state is MountState.MOUNTED:
        where = (
            f" on {printable_label(source.mount_points[0])}"
            if source.mount_points
            else ""
        )
        return f"mounted{where}", "$warning"
    if source.access is AccessState.DENIED:
        return "no access", "$error"
    return "", "$foreground"


def _row(source: SourceDescriptor, width: int) -> Label:
    """One aligned row. Every value is plain, printable text, never markup."""
    filesystem = printable_label(source.filesystem) if source.filesystem else ""
    return Label(
        Content.assemble(
            (_fit(printable_label(source.label), width), "bold"),
            "  ",
            format_size(source.size_hint).rjust(_SIZE_WIDTH),
            "  ",
            (_fit(source.kind.value, _KIND_WIDTH), "$foreground-muted"),
            "  ",
            (_fit(filesystem, _FS_WIDTH), "$foreground-muted"),
            "  ",
            _state(source),
        ),
        markup=False,
        classes="source-row",
    )


class ChoiceMark(LiveLabel):
    """Radio mark in front of a source."""

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__("○", id=id, classes="choice-mark", markup=False)

    def set_chosen(self, chosen: bool) -> None:
        self.update("●" if chosen else "○")
        self.set_class(chosen, "-chosen")


class SourceList(ListView):
    """The highlighted device is the chosen one, unless an image is."""

    class Submitted(Message):
        """Enter was pressed on a device."""

    class Chosen(Message):
        """The user moved to a device or clicked on it."""

    def __init__(self, *children: Any, **kwargs: Any) -> None:
        super().__init__(*children, id="source-list", **kwargs)
        self._sources: tuple[SourceDescriptor, ...] = ()

    async def show(self, sources: tuple[SourceDescriptor, ...]) -> None:
        if sources == self._sources:
            return
        self._sources = sources
        await self.clear()
        width = name_width(sources)
        await self.extend(
            RoundRow(ChoiceMark(), _row(source, width), id=f"source-{index}")
            for index, source in enumerate(sources)
        )

    @property
    def sources(self) -> tuple[SourceDescriptor, ...]:
        return self._sources

    def selected(self) -> SourceDescriptor | None:
        index = self.index
        if index is None or not 0 <= index < len(self._sources):
            return None
        return self._sources[index]

    def mark(self, *, in_use: bool) -> None:
        for index, mark in enumerate(self.query(ChoiceMark)):
            mark.set_chosen(in_use and index == self.index)

    def action_select_cursor(self) -> None:
        self.post_message(self.Submitted())

    def action_cursor_down(self) -> None:
        super().action_cursor_down()
        self.post_message(self.Chosen())

    def action_cursor_up(self) -> None:
        super().action_cursor_up()
        self.post_message(self.Chosen())

    def on_list_view_selected(self) -> None:
        self.post_message(self.Chosen())
