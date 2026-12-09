"""First screen: what to search for, and where (a device or a disk image)."""

from __future__ import annotations

from typing import ClassVar

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.markup import escape
from textual.message import Message
from textual.screen import Screen
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    ListView,
    Select,
    Static,
    TextArea,
)

from recoverpy.lib.application.models import ControllerSnapshot
from recoverpy.lib.search.models import Encoding
from recoverpy.lib.storage.models import SourceDescriptor
from recoverpy.lib.text.text_processing import printable_label
from recoverpy.ui import motion
from recoverpy.ui.host import host, sync_bindings
from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.widgets.banner import Banner
from recoverpy.ui.widgets.source_list import SourceList, columns_header, name_width

_ENTRANCE_DURATION = 0.35
_ENTRANCE_STAGGER = 0.07
_ROOMY_HEIGHT = 30
_EMPTY_CARD_HEIGHT = 6


class ParamsScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+s", "start_search", "Start search", priority=True),
        Binding("ctrl+o", "browse_image", "Open image", priority=True),
        Binding("ctrl+r", "refresh_sources", "Refresh devices", priority=True),
        Binding("ctrl+t", "toggle_technical", "Technical devices", priority=True),
    ]

    class StartRequested(Message):
        """The user asked to search `text` in an image path or a device."""

        def __init__(
            self,
            text: str,
            image_path: str | None,
            descriptor: SourceDescriptor | None,
            encoding: Encoding = Encoding.UTF8,
        ) -> None:
            super().__init__()
            self.text = text
            self.encoding = encoding
            self.image_path = image_path
            self.descriptor = descriptor

    def __init__(self, *, initial_image: str | None = None, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._initial_image = initial_image
        self._has_entered = False
        self._discovered: tuple[SourceDescriptor, ...] = ()
        self._show_technical = False

    def compose(self) -> ComposeResult:
        self._search_input = TextArea(
            id="search-input", soft_wrap=True, show_line_numbers=False, tab_behavior="focus"
        )
        self._search_input.border_subtitle = ""
        self._encoding_select: Select[Encoding] = Select(
            [(encoding.value, encoding) for encoding in Encoding],
            value=Encoding.UTF8,
            allow_blank=False,
            compact=True,
            id="encoding-select",
        )
        self._encoding_select.tooltip = (
            "How the text is written on the disk. UTF-8 is the most common; "
            "Windows often uses UTF-16 LE. Hex bytes: write bytes as 52 65 63 6F."
        )
        self._image_input = Input(
            value=self._initial_image or "",
            placeholder="Path to a disk image file (.img, .dd, .raw…)",
            id="image-path-input",
        )
        self._start_button = Button(
            "Start search", id="start-search-button", disabled=True, variant="primary"
        )
        self._banner = Banner(id="params-banner")
        self._source_list = SourceList()
        self._empty_state = Static(
            "[b $warning]∅[/]  [b]No device discovered[/b]\n"
            "Open a disk image below, or press [b $primary]Ctrl+R[/] to refresh.",
            id="partition-empty",
        )
        self._columns = Static(columns_header(), id="partition-columns")
        self._search_card = Vertical(id="search-card", classes="card params-card")
        self._search_card.border_title = "Search"
        self._sources_card = Vertical(id="partitions-card", classes="card params-card")
        self._sources_card.border_title = "Devices"
        self._sources_card.border_subtitle = "scanning…"
        self._image_card = Horizontal(id="image-card", classes="card params-card")
        self._image_card.border_title = "Or a disk image"

        yield Header(icon="◆")
        with Vertical(id="params-body"):
            yield self._banner
            with self._search_card:
                yield self._search_input
                with Horizontal(id="search-options"):
                    yield Static(
                        "Any fragment of the lost file. Several lines: each must appear nearby.",
                        classes="hint",
                        id="search-hint",
                    )
                    yield self._encoding_select
            with self._sources_card:
                yield self._columns
                yield self._source_list
                yield self._empty_state
            with self._image_card:
                yield self._image_input
                yield Button("Browse…", id="browse-image-button", variant="default")
            with Horizontal(id="params-actions", classes="action-bar params-card"):
                yield self._start_button
                yield Static(
                    "[b $primary]Ctrl+S[/] start  [dim]·[/]  [b $primary]Ctrl+O[/] image"
                    "  [dim]·[/]  [b $primary]Ctrl+R[/] refresh",
                    id="params-keys",
                )
        yield Footer()

    def on_mount(self) -> None:
        self.set_focus(self._search_input)
        self._empty_state.display = True
        self._columns.display = False
        self._source_list.display = False
        self._adapt_to_size(self.size.width, self.size.height)
        self._play_entrance()

    # ------------------------------------------------------------ visual polish
    def _play_entrance(self) -> None:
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
        self._banner.update_layout_for(width, height)
        self.set_class(height >= _ROOMY_HEIGHT, "-roomy")

    def on_screen_suspend(self) -> None:
        self._banner.pause_animation()

    def on_screen_resume(self) -> None:
        self._banner.resume_animation()

    # ---------------------------------------------------------------- snapshot
    async def apply_snapshot(self, snapshot: ControllerSnapshot) -> None:
        report = snapshot.discovery
        if report is None:
            return
        self._discovered = report.sources
        await self._show_sources()
        if snapshot.discovering:
            self._sources_card.border_subtitle = "scanning…"
        elif report.errors and not report.sources:
            self._sources_card.border_subtitle = "[$error]discovery failed[/]"
        else:
            self._refresh_sources_subtitle()
        self._refresh_start_button()

    def _visible_sources(self) -> tuple[SourceDescriptor, ...]:
        if self._show_technical:
            return self._discovered
        return tuple(source for source in self._discovered if not source.technical)

    async def _show_sources(self) -> None:
        sources = self._visible_sources()
        if sources != self._source_list.sources:
            await self._source_list.show(sources)
            self._columns.update(columns_header(name_width(sources)))
            if sources:
                motion.stagger_in(
                    self._source_list.children, delay=0.15, step=0.035, duration=0.25
                )
        empty = not sources
        self._empty_state.display = empty
        self._columns.display = not empty
        self._source_list.display = not empty
        self._sources_card.styles.max_height = _EMPTY_CARD_HEIGHT if empty else len(sources) + 3

    async def action_toggle_technical(self) -> None:
        """Show or hide loop devices, RAM disks and other technical sources."""
        self._show_technical = not self._show_technical
        await self._show_sources()
        self._refresh_sources_subtitle()
        self._refresh_start_button()

    def _refresh_sources_subtitle(self) -> None:
        selected = self._source_list.selected()
        if selected is not None and "mounted" in self._highlighted_classes():
            label = escape(printable_label(selected.label))
            self._sources_card.border_subtitle = (
                f"[$warning]⚠ {label} is mounted: unmount it for safer recovery[/]"
            )
            return
        shown = len(self._source_list.sources)
        noun = "device" if shown == 1 else "devices"
        subtitle = f"{shown} {noun} found"
        hidden = len(self._discovered) - shown
        if hidden:
            subtitle += f" · {hidden} technical hidden (Ctrl+T)"
        self._sources_card.border_subtitle = subtitle

    def _highlighted_classes(self) -> set[str]:
        child = self._source_list.highlighted_child
        return set(child.classes) if child is not None else set()

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if event.list_view is self._source_list:
            self._refresh_sources_subtitle()
            self._refresh_start_button()

    # ---------------------------------------------------------------- behaviour
    def _query_text(self) -> str:
        return self._search_input.text

    def _image_path(self) -> str | None:
        value = self._image_input.value
        return value if value.strip() else None

    def _refresh_start_button(self) -> None:
        has_query = bool(self._query_text().strip())
        has_source = self._image_path() is not None or self._source_list.selected() is not None
        self._start_button.disabled = not (has_query and has_source)
        sync_bindings(self, self._start_button.disabled)

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        size = len(event.text_area.text.encode("utf-8", "surrogatepass"))
        unit = "byte" if size == 1 else "bytes"
        self._search_card.border_subtitle = f"{size} {unit}" if size else ""
        self._refresh_start_button()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input is self._image_input:
            self._refresh_start_button()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "start-search-button":
            self.action_start_search()
        elif event.button.id == "browse-image-button":
            self.action_browse_image()

    def action_start_search(self) -> None:
        text = self._query_text()
        chosen = self._encoding_select.value
        encoding = chosen if isinstance(chosen, Encoding) else Encoding.UTF8
        problem = host(self).controller.query_problem(text, encoding)
        if problem is not None:
            self.notify(problem, severity="warning")
            return
        image = self._image_path()
        descriptor = None if image is not None else self._source_list.selected()
        if image is None and descriptor is None:
            self.notify("Choose a device or a disk image first.", severity="warning")
            return
        self.app.post_message(self.StartRequested(text, image, descriptor, encoding))

    def action_browse_image(self) -> None:
        def chosen(path: str | None) -> None:
            if path is not None:
                self._image_input.value = path
                self._refresh_start_button()

        self.app.push_screen(PathPickerScreen("file"), chosen)

    def action_refresh_sources(self) -> None:
        host(self).controller.refresh_sources()
        self._sources_card.border_subtitle = "scanning…"

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "start_search" and self._start_button.disabled:
            return None
        return True
