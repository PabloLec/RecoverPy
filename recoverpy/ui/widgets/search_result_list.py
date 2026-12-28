"""Paged list of search hits (one bounded page of rows at a time)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, ClassVar

from textual.binding import Binding, BindingType
from textual.content import Content
from textual.widgets import Label, ListItem, ListView

from recoverpy.lib.search.models import Hit, ResultRow
from recoverpy.lib.text.text_processing import UTF8, TextForm, printable_line
from recoverpy.ui import motion
from recoverpy.ui.widgets.rounded import RoundRow

# Cells reserved around the preview text besides the block digits: row accent
# bar (1), row padding (2), gap after the block column (2) and scrollbar (1).
_ROW_CHROME_WIDTH = 6
_MIN_BLOCK_DIGITS = 5
_BLOCK_GAP = 2
_FALLBACK_PREVIEW_WIDTH = 200
_HIGHLIGHT_STYLE = "bold $on-mark on $primary"
_ELLIPSIS = "…"
_NEW_ROWS = 40  # at each call: a whole page at once would freeze the screen


def render_preview(line: str, max_width: int, highlight: re.Pattern[str] | None = None) -> Content:
    """Return the preview line fitted to `max_width` cells.

    The window is shifted so that the first match of `highlight` is
    visible, and every visible match is highlighted.
    Text is wrapped in `Content` verbatim, so it is never parsed as markup.
    """
    found = highlight.search(line) if highlight else None
    match = found.start() if found else -1
    start = 0
    context = max(1, max_width // 4)
    prefix = ""
    if max_width > 0 and match > context:
        # Keep roughly a quarter of the row as leading context so the match
        # and what follows it (often the interesting part) stay visible.
        start = match - context
        prefix = _ELLIPSIS
    # Matches near the start are shown as-is: padding them into the
    # KWIC column left a large empty gap after the block.
    visible = prefix + line[start:]
    content = Content(visible)
    if highlight:
        for found in highlight.finditer(visible):
            content = content.stylize(_HIGHLIGHT_STYLE, *found.span())
    if max_width > 0:
        content = content.truncate(max_width, ellipsis=True)
    return content


@dataclass(slots=True)
class _ResultRow:
    """Widgets displaying one result (created on the UI thread)."""

    hit: Hit
    copies: int
    line: str
    list_item: ListItem
    block_label: Label
    label: Label
    copies_label: Label

    def count(self, copies: int) -> None:
        self.copies = copies
        self.copies_label.update(_times(copies))
        self.copies_label.display = copies > 1


def _times(copies: int) -> str:
    return f"  ×{copies:,}" if copies > 1 else ""


def _build_row(row: ResultRow, key: str, form: TextForm) -> _ResultRow:
    hit = row.hit
    # Recovered data is untrusted: markup stays disabled on every label.
    line = printable_line(hit.preview, form.aligned_to(hit.offset), hit.preview_offset)
    block_label = Label(str(hit.block_index), markup=False, classes="search-block")
    label = Label(line, markup=False, classes="search-line")
    copies_label = Label("", markup=False, classes="search-copies")
    list_item = RoundRow(
        block_label,
        label,
        copies_label,
        id=f"result-{key}-{hit.block_index}",
    )
    built = _ResultRow(hit, row.copies, line, list_item, block_label, label, copies_label)
    built.count(row.copies)
    return built


class SearchResultList(ListView):
    """Shows one page of retained hits; never one widget per retained hit."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "screen.open_result", "Open")
    ]

    def __init__(self, *children: Any, **kwargs: Any) -> None:
        super().__init__(*children, **kwargs)
        self.highlight: re.Pattern[str] | None = None
        self.form = UTF8  # encoding of the search; each hit sets the parity
        self._rows: list[_ResultRow] = []
        self._page_key: tuple[int, int, int] | None = None
        self._block_digits = _MIN_BLOCK_DIGITS
        self.id = "search-result-list"

    @property
    def hits(self) -> tuple[Hit, ...]:
        return tuple(row.hit for row in self._rows)

    async def show_page(self, key: tuple[int, int, int], rows: tuple[ResultRow, ...]) -> None:
        """Display `rows` for page `key` = (run id, version of the view, page).

        Same key: append the new rows only, and update the number of copies.
        New key: rebuild (bounded page). Many new rows come over a few calls.
        """
        if key != self._page_key:
            self._page_key = key
            self._rows.clear()
            await self.clear()
        for index, (shown, row) in enumerate(zip(self._rows, rows, strict=False)):
            if shown.copies != row.copies:
                shown.count(row.copies)
                self._resize_item(index)
        if len(rows) == len(self._rows):
            return
        tag = "-".join(str(part) for part in key)
        new_rows = [_build_row(row, tag, self.form) for row in rows[len(self._rows) :][:_NEW_ROWS]]
        if not new_rows:
            return
        first_new = len(self._rows)
        self._rows.extend(new_rows)
        digits = max(
            self._block_digits, *(len(str(r.hit.block_index)) for r in new_rows)
        )
        if digits != self._block_digits:
            self._block_digits = digits
            self.on_resize()
        for index in range(first_new, len(self._rows)):
            self._resize_item(index)
        await self.extend(row.list_item for row in new_rows)
        if self.highlighted_child is None:
            self.index = 0
        if first_new < self.size.height + int(self.scroll_y):
            for row in new_rows[: max(0, self.size.height - first_new)]:
                motion.fade_in(row.list_item, duration=motion.BASE)

    def selected_hit(self) -> Hit | None:
        if self.highlighted_child is None:
            return None
        index = self.index
        if not 0 <= index < len(self._rows):
            return None
        return self._rows[index].hit

    def list_item_at(self, index: int) -> ListItem:
        return self._rows[index].list_item

    def on_resize(self) -> None:
        for index in range(len(self._rows)):
            self._resize_item(index)

    def _preview_width(self) -> int:
        if self.size.width <= 0:
            return _FALLBACK_PREVIEW_WIDTH
        return max(1, self.size.width - self._block_digits - _ROW_CHROME_WIDTH)

    def _resize_item(self, index: int) -> None:
        row = self._rows[index]
        row.block_label.styles.width = self._block_digits + _BLOCK_GAP
        row.label.update(
            render_preview(
                row.line, max(1, self._preview_width() - len(_times(row.copies))), self.highlight
            )
        )
