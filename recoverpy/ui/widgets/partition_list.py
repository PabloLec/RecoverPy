"""A Textual ListView Widget for displaying partitions."""


from textual.content import Content
from textual.message import Message
from textual.widgets import Label, ListItem, ListView

from recoverpy.lib.storage.block_device_inventory import (
    DeviceDiscoveryError,
    get_partitions,
)
from recoverpy.log.logger import error_tag, log
from recoverpy.models.partition import Partition

_NAME_WIDTH_RANGE = (6, 18)
_FS_WIDTH = 8
_SIZE_WIDTH = 9
_TYPE_WIDTH = 9
_SIZE_UNITS = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")

MOUNTED_TOOLTIP = (
    "Mounted filesystem: data may be overwritten while you search.\n"
    "Unmount it (or remount read-only) for the best recovery chances."
)


def format_size(size_bytes: int) -> str:
    """Human readable binary size, or an em dash when unknown."""
    if size_bytes <= 0:
        return "—"
    size = float(size_bytes)
    for unit in _SIZE_UNITS:
        if size < 1024 or unit == _SIZE_UNITS[-1]:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return "—"  # pragma: no cover - loop always returns


def _fit(text: str, width: int) -> str:
    """Pad or truncate (with an ellipsis) plain text to an exact width."""
    if len(text) <= width:
        return text.ljust(width)
    return text[: max(width - 1, 0)] + "…"


def _display_fs(partition: Partition) -> str:
    return partition.fs_type if partition.fs_type != "unknown" else "—"


def columns_header(name_width: int = _NAME_WIDTH_RANGE[1]) -> Content:
    """Column titles aligned with the rows built by `_get_label`."""
    style = "bold $foreground-muted"
    return Content.assemble(
        ("  " + "DEVICE".ljust(name_width), style),
        " ",
        ("FS".ljust(_FS_WIDTH), style),
        " ",
        ("SIZE".rjust(_SIZE_WIDTH), style),
        "  ",
        ("TYPE".ljust(_TYPE_WIDTH), style),
        " ",
        ("STATUS", style),
    )


def _get_label(partition: Partition, name_width: int = _NAME_WIDTH_RANGE[1]) -> Label:
    """Build one aligned, single-line row. All partition data is plain text."""
    if partition.is_mounted:
        status = ("● ", "bold $warning")
        mount: tuple[str | tuple[str, str], ...] = (
            ("mounted", "$warning"),
            (f" on {partition.mount_point}", "$foreground-muted")
            if partition.mount_point
            else "",
        )
    else:
        status = ("○ ", "$success")
        mount = (("not mounted", "$foreground-muted"),)

    fs_known = partition.fs_type != "unknown"
    fs_style = "bold $primary" if fs_known else "$foreground-muted"
    content = Content.assemble(
        status,
        (_fit(partition.name, name_width), "bold"),
        " ",
        (_fit(_display_fs(partition), _FS_WIDTH), fs_style),
        " ",
        (format_size(partition.size_bytes).rjust(_SIZE_WIDTH), "$foreground"),
        "  ",
        (_fit(partition.device_type, _TYPE_WIDTH), "$secondary"),
        " ",
        *mount,
    )
    return Label(content, markup=False, classes="partition-row")


def _get_partition_id(partition: Partition) -> str:
    return "".join(filter(str.isalnum, partition.name))


def _name_width(partitions: list[Partition]) -> int:
    low, high = _NAME_WIDTH_RANGE
    longest = max((len(partition.name) for partition in partitions), default=low)
    return min(max(longest, low), high)


class PartitionList(ListView):
    class Updated(Message):
        """Posted after the partition list has been (re)populated."""

        def __init__(
            self,
            count: int,
            failed: bool = False,
            name_width: int = _NAME_WIDTH_RANGE[0],
        ) -> None:
            super().__init__()
            self.count = count
            self.failed = failed
            self.name_width = name_width

    def __init__(self, *children, **kwargs) -> None:  # type: ignore
        super().__init__(*children, id="partition-list", **kwargs)
        self.list_items: dict[str | None, Partition] = {}

    async def on_mount(self) -> None:
        await self.set_partitions()

    async def set_partitions(self, filtered: bool = True) -> None:
        try:
            partitions = get_partitions(filtered)
        except DeviceDiscoveryError as error:
            log.error("partition_list - Discovery failed: %s", error_tag(error))
            if self.app:
                self.notify(str(error), severity="error")
            self.post_message(self.Updated(len(self.list_items), failed=True))
            return

        await self.clear()
        self.list_items.clear()
        name_width = _name_width(partitions)
        for partition in partitions:
            log.debug("partition_list - Appending partition")
            list_item = self._create_list_item(partition, name_width)
            self.list_items[list_item.id] = partition
            await self.append(list_item)
        self.post_message(self.Updated(len(self.list_items), name_width=name_width))

    def _create_list_item(
        self, partition: Partition, name_width: int = _NAME_WIDTH_RANGE[1]
    ) -> ListItem:
        list_item = ListItem(
            _get_label(partition, name_width), id=_get_partition_id(partition)
        )
        if partition.is_mounted:
            list_item.add_class("mounted")
            list_item.tooltip = MOUNTED_TOOLTIP
        return list_item
