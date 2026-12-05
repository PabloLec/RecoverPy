"""First screen displayed to the user.
Allows user to enter search string and select partition."""

from __future__ import annotations

from collections.abc import Generator
from typing import ClassVar

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.markup import escape
from textual.message import Message
from textual.screen import Screen
from textual.widgets import Button, Checkbox, Footer, Header, Input, ListView, Static

from recoverpy.log.logger import log
from recoverpy.models.partition import Partition
from recoverpy.ui import motion
from recoverpy.ui.widgets.banner import Banner
from recoverpy.ui.widgets.partition_list import PartitionList, columns_header

_ENTRANCE_DURATION = 0.35
_ENTRANCE_STAGGER = 0.07
_ROOMY_HEIGHT = 30
_EMPTY_CARD_HEIGHT = 8


class _CheckToggle(Checkbox):
    """Checkbox with a check mark instead of Textual's default "X"."""

    BUTTON_INNER = "✓"


class ParamsScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "start_search", "Start search", priority=True),
        Binding("f", "toggle_partition_filter", "Toggle filter"),
    ]

    _partition_list: PartitionList | None = None
    _has_entered: bool = False

    class Continue(Message):
        def __init__(self, searched_string: str, selected_partition: str) -> None:
            super().__init__()
            self.searched_string = searched_string
            self.selected_partition = selected_partition

    def compose(self) -> ComposeResult:
        self._search_input = Input(
            name="search",
            id="search-input",
            placeholder="Text to look for in raw disk blocks…",
        )
        self._filter_checkbox = _CheckToggle(
            "Hide loop & swap", True, id="filter-checkbox"
        )
        self._filter_checkbox.tooltip = "Toggle with f"
        self._start_search_button = Button(
            label="Start search",
            id="start-search-button",
            disabled=True,
            variant="primary",
        )
        self._banner = Banner(id="params-banner")
        self._empty_state = Static(
            "[b $warning]∅[/]  [b]No partition found[/b]\n"
            "Press [b $primary]f[/] to show loop & swap devices, or run as root.",
            id="partition-empty",
        )
        self._columns = Static(columns_header(), id="partition-columns")
        self._search_card = Vertical(id="search-card", classes="card params-card")
        self._partitions_card = Vertical(
            id="partitions-card", classes="card params-card"
        )
        self._search_card.border_title = "Search"
        self._partitions_card.border_title = "Partitions"
        self._partitions_card.border_subtitle = "scanning…"
        self._partition_count = 0

        yield Header(icon="◆")
        with Vertical(id="params-body"):
            yield self._banner
            with self._search_card:
                yield self._search_input
                yield Static(
                    "Any fragment of the lost file: a sentence, a variable name…",
                    classes="hint",
                    id="search-hint",
                )
            with self._partitions_card:
                yield self._columns
                yield from self._yield_partition_list()
                yield self._empty_state
            with Horizontal(id="params-actions", classes="action-bar params-card"):
                yield self._start_search_button
                yield self._filter_checkbox
                yield Static(
                    "[b $primary]⏎[/] start  [dim]·[/]  [b $primary]f[/] filter",
                    id="params-keys",
                )
        yield Footer()
        log.debug("params - Parameters screen composed")

    def _yield_partition_list(self) -> Generator[PartitionList, None, None]:
        if self._partition_list is None:
            self._partition_list = PartitionList()
        yield self._partition_list

    def on_mount(self) -> None:
        self.set_focus(self._search_input)
        self._empty_state.display = False
        self._adapt_to_size(self.size.width, self.size.height)
        self._play_entrance()

    # ------------------------------------------------------------ visual polish
    def _play_entrance(self) -> None:
        """Fade the cards in, one after the other, on first display only."""
        if self._has_entered:
            return
        self._has_entered = True
        motion.stagger_in(
            self.query(".params-card, #params-banner"),
            step=_ENTRANCE_STAGGER,
            duration=_ENTRANCE_DURATION,
        )

    def on_resize(self, event: events.Resize) -> None:
        self._adapt_to_size(event.size.width, event.size.height)

    def _adapt_to_size(self, width: int, height: int) -> None:
        """Big banner and airier cards only when the terminal has room for them."""
        self._banner.update_layout_for(width, height)
        self.set_class(height >= _ROOMY_HEIGHT, "-roomy")

    def on_screen_suspend(self) -> None:
        self._banner.pause_animation()

    def on_screen_resume(self) -> None:
        self._banner.resume_animation()

    def on_partition_list_updated(self, message: PartitionList.Updated) -> None:
        self._partition_count = message.count
        if message.failed and message.count == 0:
            self._partitions_card.border_subtitle = "[$error]discovery failed[/]"
        else:
            self._refresh_partitions_subtitle()
        self._columns.update(columns_header(message.name_width))
        is_empty = message.count == 0
        # Grow with the list (border + column titles + rows), never beyond it, so
        # the content column stays compact and centered on tall terminals.
        self._partitions_card.styles.max_height = (
            _EMPTY_CARD_HEIGHT if is_empty else message.count + 3
        )
        self._empty_state.display = is_empty
        self._columns.display = not is_empty
        if self._partition_list is not None:
            self._partition_list.display = not is_empty
            # Rows cascade in after each (re)population, e.g. toggling the filter.
            motion.stagger_in(
                self._partition_list.children, delay=0.15, step=0.035, duration=0.25
            )

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if event.list_view is self._partition_list:
            self._refresh_partitions_subtitle()

    def _refresh_partitions_subtitle(self) -> None:
        """Count of partitions, or a warning when a mounted one is selected."""
        partition_list = self._partition_list
        highlighted = (
            partition_list.highlighted_child if partition_list is not None else None
        )
        if partition_list is not None and highlighted and highlighted.has_class("mounted"):
            name = escape(partition_list.list_items[highlighted.id].name)
            self._partitions_card.border_subtitle = (
                f"[$warning]⚠ {name} is mounted: unmount it for safer recovery[/]"
            )
            return
        noun = "partition" if self._partition_count == 1 else "partitions"
        self._partitions_card.border_subtitle = f"{self._partition_count} {noun} found"

    def _refresh_search_subtitle(self, value: str) -> None:
        size = len(value.encode("utf-8"))
        unit = "byte" if size == 1 else "bytes"
        self._search_card.border_subtitle = f"{size} {unit}" if value else ""

    # ------------------------------------------------------------ behaviour
    async def on_button_pressed(self) -> None:
        if self._partition_list is None:
            log.warning("Partition list not initialized")
            self.notify("Partition list is not available yet.", severity="warning")
            return

        highlighted_child = self._partition_list.highlighted_child
        searched_string = self._search_input.value.strip()

        if highlighted_child is None:
            log.warning("No partition selected for search")
            self.notify("Select a partition before starting search.", severity="warning")
            return

        if not searched_string:
            log.warning("No search string entered")
            self.notify("Enter a search string before starting search.", severity="warning")
            return

        selected_partition: Partition = self._partition_list.list_items[
            highlighted_child.id
        ]

        log.info(
            f"User selected partition {selected_partition.get_full_name()} and search string `{searched_string}`"
        )

        self.app.post_message(
            self.Continue(searched_string, selected_partition.get_full_name())
        )

    async def on_input_changed(self, event: Input.Changed) -> None:
        self._start_search_button.disabled = len(event.value.strip()) == 0
        self._refresh_search_subtitle(event.value)

    async def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if self._partition_list is not None:
            await self._partition_list.set_partitions(event.value)

    async def action_start_search(self) -> None:
        await self.on_button_pressed()

    def action_toggle_partition_filter(self) -> None:
        self._filter_checkbox.toggle()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action != "start_search":
            return True

        if self._partition_list is None:
            return None
        if not self._search_input.value.strip():
            return None
        if self._partition_list.highlighted_child is None:
            return None
        return True
