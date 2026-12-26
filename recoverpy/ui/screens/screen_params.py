"""First screen: what to search for, and where (a device or a disk image)."""

from __future__ import annotations

from typing import ClassVar

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import Screen
from textual.widgets import Button, Footer, Input, Label, ListView, Select, TextArea

from recoverpy.lib.application.models import ControllerSnapshot
from recoverpy.lib.search.models import Encoding
from recoverpy.lib.storage.models import SourceDescriptor
from recoverpy.ui.host import host, sync_bindings
from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.widgets.query_area import QueryArea
from recoverpy.ui.widgets.source_list import SourceList
from recoverpy.ui.widgets.top_bar import TopBar


class ParamsScreen(Screen[None]):
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+s", "start_search", "Search", priority=True),
        Binding("ctrl+o", "browse_image", "Open image", priority=True),
        Binding("ctrl+r", "refresh_sources", "Refresh", priority=True),
        Binding("ctrl+t", "toggle_technical", "All devices", priority=True),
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

    def __init__(
        self, *, initial_image: str | None = None, device_note: str = "", **kwargs: object
    ) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._initial_image = initial_image
        self._device_note = device_note
        self._discovered: tuple[SourceDescriptor, ...] = ()
        self._show_technical = False

    def compose(self) -> ComposeResult:
        self._search_input = QueryArea(
            id="search-input",
            soft_wrap=True,
            show_line_numbers=False,
            tab_behavior="focus",
            highlight_cursor_line=False,
            placeholder="Text to find",
        )
        self._encoding_select: Select[Encoding] = Select(
            [(encoding.value, encoding) for encoding in Encoding],
            value=Encoding.UTF8,
            allow_blank=False,
            id="encoding-select",
        )
        self._start_button = Button(
            "Search", id="start-search-button", disabled=True, variant="primary"
        )
        self._source_list = SourceList()
        self._no_source = Label("", id="no-source")
        self._image_input = Input(value=self._initial_image or "", id="image-path-input")
        self._image_input.border_title = "Disk image"

        yield TopBar(trail=False)
        with Vertical(classes="page"):
            with Horizontal(id="query-row", classes="field-row"):
                yield self._search_input
                yield self._encoding_select
                yield self._start_button
            with Horizontal(id="devices-title"):
                yield Label("Devices", classes="title")
                yield Label(self._device_note, id="device-note", markup=False)
            yield self._source_list
            yield self._no_source
            with Horizontal(id="image-row", classes="field-row"):
                yield self._image_input
                yield Button("Browse", id="browse-image-button")
        yield Footer(show_command_palette=False)

    def on_mount(self) -> None:
        self.set_focus(self._search_input)
        self._source_list.display = False

    # ---------------------------------------------------------------- snapshot
    async def apply_snapshot(self, snapshot: ControllerSnapshot) -> None:
        report = snapshot.discovery
        if report is None:
            return
        self._discovered = report.sources
        failed = bool(report.errors) and not report.sources
        self._no_source.update("Devices could not be listed" if failed else "No device")
        await self._show_sources()

    def _visible_sources(self) -> tuple[SourceDescriptor, ...]:
        if self._show_technical:
            return self._discovered
        return tuple(source for source in self._discovered if not source.technical)

    async def _show_sources(self) -> None:
        sources = self._visible_sources()
        await self._source_list.show(sources)
        self._source_list.display = bool(sources)
        self._source_list.styles.max_height = len(sources)  # the image field follows it
        self._no_source.display = not sources
        self._refresh_start()

    # --------------------------------------------------------------- behaviour
    def _image_path(self) -> str | None:
        value = self._image_input.value
        return value if value.strip() else None

    def _refresh_start(self) -> None:
        image = self._image_path()
        # An image takes precedence: the list shows that no device is used.
        self._source_list.set_class(image is not None, "-unused")
        has_source = image is not None or self._source_list.selected() is not None
        self._start_button.disabled = not (self._search_input.text.strip() and has_source)
        sync_bindings(self, self._start_button.disabled)

    @on(TextArea.Changed)
    @on(Input.Changed)
    @on(ListView.Highlighted)
    def _choice_changed(self) -> None:
        self._refresh_start()

    @on(ListView.Selected)
    def _device_chosen(self) -> None:
        self._image_input.value = ""

    @on(QueryArea.Submitted)
    @on(Input.Submitted)
    @on(Button.Pressed, "#start-search-button")
    def action_start_search(self) -> None:
        text = self._search_input.text
        if not text.strip():
            self.set_focus(self._search_input)
            return
        chosen = self._encoding_select.value
        encoding = chosen if isinstance(chosen, Encoding) else Encoding.UTF8
        problem = host(self).controller.query_problem(text, encoding)
        if problem is not None:
            self.notify(problem, severity="warning")
            return
        image = self._image_path()
        descriptor = None if image is not None else self._source_list.selected()
        if image is None and descriptor is None:
            self.notify("Choose a device or a disk image.", severity="warning")
            return
        self.app.post_message(self.StartRequested(text, image, descriptor, encoding))

    @on(Button.Pressed, "#browse-image-button")
    def action_browse_image(self) -> None:
        def chosen(path: str | None) -> None:
            if path is not None:
                self._image_input.value = path

        self.app.push_screen(PathPickerScreen("file"), chosen)

    def action_refresh_sources(self) -> None:
        host(self).controller.refresh_sources()

    async def action_toggle_technical(self) -> None:
        """Show or hide loop devices, RAM disks and other technical sources."""
        self._show_technical = not self._show_technical
        await self._show_sources()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "start_search" and self._start_button.disabled:
            return None
        return True
