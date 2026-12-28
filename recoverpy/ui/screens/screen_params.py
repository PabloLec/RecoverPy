"""First screen: what to search for, and where (a device or a disk image)."""

from __future__ import annotations

from typing import Any, ClassVar

from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import Input, Select, TextArea

from recoverpy.lib.application.models import ControllerSnapshot
from recoverpy.lib.search.models import Encoding, SearchTerms
from recoverpy.lib.storage.models import SourceDescriptor
from recoverpy.ui import motion
from recoverpy.ui.host import sync_bindings
from recoverpy.ui.screens.page import PageScreen
from recoverpy.ui.screens.screen_path_picker import PathPickerScreen
from recoverpy.ui.widgets.actions import Action, ActionBar
from recoverpy.ui.widgets.banner import Banner
from recoverpy.ui.widgets.live_label import LiveLabel
from recoverpy.ui.widgets.path_input import PathInput
from recoverpy.ui.widgets.query_area import QueryArea
from recoverpy.ui.widgets.rounded import Card, RoundCheckbox, RoundSelect
from recoverpy.ui.widgets.source_list import (
    ChoiceMark,
    SourceList,
    columns_header,
    name_width,
)


class ParamsScreen(PageScreen[None]):
    LAYOUT = "-home"
    ENTRANCE_DELAY = motion.BASE
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("ctrl+s", "start_search", "Search", priority=True),
        Binding("ctrl+o", "browse_image", "Open image", priority=True),
        Binding("ctrl+r", "refresh_sources", "Refresh", priority=True),
        Binding("ctrl+t", "toggle_technical", "All devices", priority=True),
    ]

    class StartRequested(Message):
        """The user asked for a search in an image path or a device."""

        def __init__(
            self,
            terms: SearchTerms,
            image_path: str | None,
            descriptor: SourceDescriptor | None,
        ) -> None:
            super().__init__()
            self.terms = terms
            self.image_path = image_path
            self.descriptor = descriptor

    def __init__(
        self, *, initial_image: str | None = None, device_note: str = "", **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self._initial_image = initial_image
        self._device_note = device_note
        self._discovered: tuple[SourceDescriptor, ...] = ()
        self._show_technical = False
        self._use_image = bool(initial_image)

    def compose_header(self) -> ComposeResult:
        return iter(())  # the logo is part of the page

    def compose_body(self) -> ComposeResult:
        self._search_input = QueryArea(
            id="search-input",
            soft_wrap=True,
            show_line_numbers=False,
            tab_behavior="focus",
            highlight_cursor_line=False,
            placeholder="Text to find",
        )
        self._encoding_select: Select[Encoding] = RoundSelect(
            [(encoding.value, encoding) for encoding in Encoding],
            value=Encoding.UTF8,
            allow_blank=False,
            id="encoding-select",
        )
        self._ignore_case = RoundCheckbox("Ignore case", id="ignore-case")
        self._source_list = SourceList()
        self._columns = LiveLabel("", id="source-columns")
        self._no_source = LiveLabel("", id="no-source", classes="empty")
        self._image_mark = ChoiceMark(id="image-mark")
        self._image_input = PathInput(
            value=self._initial_image or "", placeholder="Disk image", id="image-path-input"
        )
        self._banner = Banner(id="banner")

        self._source_card = Card(title="Search in", id="source-card", classes="-form -warning")
        self._source_card.note = self._device_note

        yield self._banner
        with Card(id="query-card"):
            yield self._search_input
            yield self._encoding_select
            yield self._ignore_case
            yield ActionBar(Action("start_search", "Search", "⏎", "primary"))
        with self._source_card:
            yield self._columns
            yield self._source_list
            yield self._no_source
            with Horizontal(id="image-row"):
                yield self._image_mark
                yield self._image_input
                yield ActionBar(Action("browse_image", "Browse", "^o"))

    def on_mount(self) -> None:
        self.set_focus(self._search_input)
        self._source_list.display = False
        self._columns.display = False
        self._refresh_choice()

    def on_resize(self, event: events.Resize) -> None:
        self._banner.update_layout_for(event.size.width, event.size.height)
        self.call_after_refresh(self._fit_source_card)

    def _fit_source_card(self) -> None:
        """The card is as tall as its devices; a long list scrolls inside."""
        others = [
            child
            for child in self._source_card.displayed_children
            if child is not self._source_list
        ]
        height = self._source_card.gutter.height + sum(
            child.outer_size.height + child.styles.margin.height for child in others
        )
        self._source_card.styles.max_height = height + len(self._source_list.sources)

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
        self._columns.update(columns_header(name_width(sources)))
        self._columns.display = self._source_list.display = bool(sources)
        self._no_source.display = not sources
        self._refresh_choice()
        self.call_after_refresh(self._fit_source_card)

    # --------------------------------------------------------------- behaviour
    def _image_path(self) -> str | None:
        value = self._image_input.value
        return value if value.strip() else None

    def _chosen_image(self) -> str | None:
        return self._image_path() if self._use_image else None

    def _chosen_device(self) -> SourceDescriptor | None:
        return None if self._use_image else self._source_list.selected()

    def _typed_device(self, path: str | None) -> SourceDescriptor | None:
        """The device whose path (`/dev/sdb1`) was given instead of an image."""
        return next((source for source in self._discovered if source.locator == path), None)

    def _can_start(self) -> bool:
        has_source = self._chosen_image() is not None or self._chosen_device() is not None
        return has_source and bool(self._search_input.text.strip())

    def _refresh_choice(self) -> None:
        self._image_mark.set_chosen(self._chosen_image() is not None)
        self._source_list.mark(in_use=not self._use_image)
        sync_bindings(self, self._can_start())

    @on(TextArea.Changed)
    def _query_changed(self) -> None:
        self._refresh_choice()

    @on(Select.Changed, "#encoding-select")
    def _encoding_changed(self) -> None:
        # Bytes given in hexadecimal are searched as they are.
        self._ignore_case.disabled = self._encoding() is Encoding.HEX

    @on(Input.Changed)
    def _image_changed(self) -> None:
        self._use_image = self._image_path() is not None
        self._refresh_choice()

    @on(SourceList.Chosen)
    def _device_chosen(self) -> None:
        self._use_image = False
        self._refresh_choice()

    @on(events.DescendantFocus)
    def _image_focused(self) -> None:
        if self.focused is self._image_input and self._image_path() is not None:
            self._use_image = True
            self._refresh_choice()

    @on(QueryArea.Submitted)
    @on(SourceList.Submitted)
    @on(Input.Submitted)
    def _enter_pressed(self) -> None:
        """Search, or go to what is still missing."""
        if self._can_start():
            self.action_start_search()
        elif not self._search_input.text.strip():
            self.set_focus(self._search_input)
        elif self._source_list.sources:
            self.set_focus(self._source_list)
            if self._source_list.index is None:
                self._source_list.index = 0
            self._device_chosen()
        else:
            self.set_focus(self._image_input)

    def _encoding(self) -> Encoding:
        chosen = self._encoding_select.value
        return chosen if isinstance(chosen, Encoding) else Encoding.UTF8

    def action_start_search(self) -> None:
        encoding = self._encoding()
        text = self._search_input.text
        problem = self._app.controller.query_problem(text, encoding)
        if problem is not None:
            self.notify(problem, severity="warning")
            return
        ignore_case = self._ignore_case.value and encoding is not Encoding.HEX
        terms = SearchTerms(text, encoding, ignore_case)
        image = self._chosen_image()
        device = self._chosen_device() or self._typed_device(image)
        self.app.post_message(
            self.StartRequested(terms, None if device is not None else image, device)
        )

    def action_browse_image(self) -> None:
        def chosen(path: str | None) -> None:
            if path is not None:
                self._image_input.value = path

        self.app.push_screen(PathPickerScreen("file"), chosen)

    def action_refresh_sources(self) -> None:
        self._app.controller.refresh_sources()

    async def action_toggle_technical(self) -> None:
        """Show or hide loop devices, RAM disks and other technical sources."""
        self._show_technical = not self._show_technical
        await self._show_sources()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "start_search" and not self._can_start():
            return None
        return True
