"""List of discovered sources (storage descriptors, no handle)."""

from __future__ import annotations

from typing import Any

from textual.content import Content
from textual.widgets import Label, ListItem, ListView

from recoverpy.lib.storage.models import AccessState, MountState, SourceDescriptor
from recoverpy.lib.text.text_processing import printable_label

_NAME_WIDTH_RANGE = (6, 24)
_FS_WIDTH = 8
_SIZE_WIDTH = 9
_KIND_WIDTH = 9
_SIZE_UNITS = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")

MOUNTED_TOOLTIP = (
    "Mounted filesystem: data may be overwritten while you search.\n"
    "Unmount it (or remount read-only) for the best recovery chances."
)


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
    longest = max((len(printable_label(source.label)) for source in sources), default=low)
    return min(max(longest, low), high)


def columns_header(width: int = _NAME_WIDTH_RANGE[1]) -> Content:
    style = "bold $foreground-muted"
    return Content.assemble(
        ("  " + "DEVICE".ljust(width), style),
        " ",
        ("FS".ljust(_FS_WIDTH), style),
        " ",
        ("SIZE".rjust(_SIZE_WIDTH), style),
        "  ",
        ("TYPE".ljust(_KIND_WIDTH), style),
        " ",
        ("STATUS", style),
    )


def _row(source: SourceDescriptor, width: int) -> Label:
    """One aligned row. Every value is plain, printable text, never markup."""
    if source.mount_state is MountState.MOUNTED:
        status: tuple[str, str] = ("● ", "bold $warning")
        where = f" on {printable_label(source.mount_points[0])}" if source.mount_points else ""
        state: tuple[str | tuple[str, str], ...] = (
            ("mounted", "$warning"),
            (where, "$foreground-muted"),
        )
    elif source.access is AccessState.DENIED:
        status = ("✖ ", "$error")
        state = (("access denied", "$error"),)
    else:
        status = ("○ ", "$success")
        known = source.mount_state is MountState.UNMOUNTED
        state = (("not mounted" if known else "mount unknown", "$foreground-muted"),)
    filesystem = printable_label(source.filesystem) if source.filesystem else "—"
    return Label(
        Content.assemble(
            status,
            (_fit(printable_label(source.label), width), "bold"),
            " ",
            (_fit(filesystem, _FS_WIDTH), "bold $primary" if source.filesystem else "$foreground-muted"),
            " ",
            (format_size(source.size_hint).rjust(_SIZE_WIDTH), "$foreground"),
            "  ",
            (_fit(source.kind.value, _KIND_WIDTH), "$secondary"),
            " ",
            *state,
        ),
        markup=False,
        classes="partition-row",
    )


class SourceList(ListView):
    def __init__(self, *children: Any, **kwargs: Any) -> None:
        super().__init__(*children, id="partition-list", **kwargs)
        self._sources: tuple[SourceDescriptor, ...] = ()

    async def show(self, sources: tuple[SourceDescriptor, ...]) -> None:
        if sources == self._sources:
            return
        self._sources = sources
        await self.clear()
        width = name_width(sources)
        for index, source in enumerate(sources):
            item = ListItem(_row(source, width), id=f"source-{index}")
            if source.mount_state is MountState.MOUNTED:
                item.add_class("mounted")
                item.tooltip = MOUNTED_TOOLTIP
            await self.append(item)

    @property
    def sources(self) -> tuple[SourceDescriptor, ...]:
        return self._sources

    def selected(self) -> SourceDescriptor | None:
        index = self.index
        if index is None or not 0 <= index < len(self._sources):
            return None
        return self._sources[index]
