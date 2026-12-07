"""A Textual ListView widget consuming an asyncio Queue"""

from __future__ import annotations

from asyncio import Lock, Queue, sleep
from dataclasses import dataclass
from typing import Any

from textual.content import Content
from textual.widgets import Label, ListItem, ListView

from recoverpy.log.logger import error_tag, log
from recoverpy.models.search_result import SearchResult
from recoverpy.ui import motion

# Cells reserved around the preview text besides the inode digits: row accent
# bar (1), row padding (2), gap after the inode column (2) and scrollbar (1).
_ROW_CHROME_WIDTH = 6
_MIN_INODE_DIGITS = 5
_FALLBACK_PREVIEW_WIDTH = 200
_HIGHLIGHT_STYLE = "bold $accent"
_ELLIPSIS = "…"


def render_preview(line: str, max_width: int, highlight: str = "") -> Content:
    """Return the preview line fitted to `max_width` cells.

    The window is shifted so that the first occurrence of `highlight` is
    visible, and every visible occurrence is styled with the accent color.
    Text is wrapped in `Content` verbatim, so it is never parsed as markup.
    """
    match = line.find(highlight) if highlight else -1
    start = 0
    context = max(1, max_width // 4)
    prefix = ""
    if max_width > 0 and match > context:
        # Keep roughly a quarter of the row as leading context so the match
        # and what follows it (often the interesting part) stay visible.
        start = match - context
        prefix = _ELLIPSIS
    # Matches near the start are shown as-is: padding them into the
    # KWIC column left a large empty gap after the inode.
    visible = prefix + line[start:]
    content = Content(visible)
    if highlight:
        offset = visible.find(highlight)
        while offset >= 0:
            end = offset + len(highlight)
            content = content.stylize(_HIGHLIGHT_STYLE, offset, end)
            offset = visible.find(highlight, end)
    if max_width > 0:
        content = content.truncate(max_width, ellipsis=True)
    return content


@dataclass(slots=True)
class _ResultRow:
    """Widgets displaying one search result (created on the UI thread)."""

    list_item: ListItem
    inode_label: Label
    label: Label


def _build_row(search_result: SearchResult, index: int) -> _ResultRow:
    # Recovered data is untrusted: markup stays disabled on every label.
    inode_label = Label(str(search_result.inode), markup=False, classes="search-inode")
    label = Label(search_result.line, markup=False, classes="search-line")
    list_item = ListItem(
        inode_label,
        label,
        classes="search-result-odd" if index % 2 == 0 else "search-result-even",
        id=f"search-result-{search_result.inode}",
    )
    return _ResultRow(list_item, inode_label, label)


class SearchResultList(ListView):
    def __init__(self, *children: Any, **kwargs: Any) -> None:
        super().__init__(*children, **kwargs)
        self.lock = Lock()
        self.search_results: list[SearchResult] = []
        self._rows: list[_ResultRow] = []
        self.highlight = ""
        self._inode_digits = _MIN_INODE_DIGITS
        self.id = "search-result-list"

    async def start_consumer(self, queue: Queue[SearchResult]) -> None:
        log.debug("search_result_list - Starting consumer")
        while True:
            if not self._should_add_more():
                await sleep(0.1)
                continue

            log.debug("search_result_list - Adding more results")
            search_result = await queue.get()
            await self._append(search_result)

    def get_index(self) -> int:
        return self.index or 0

    def list_item_at(self, index: int) -> ListItem:
        return self._rows[index].list_item

    async def _append(self, search_result: SearchResult) -> None:
        try:
            row = _build_row(search_result, len(self._rows))
        except RuntimeError as error:
            log.error("search_result_list - Cannot create row: %s", error_tag(error))
            return

        async with self.lock:
            self.search_results.append(search_result)
            self._rows.append(row)
            new_index = len(self.search_results) - 1
            if len(str(search_result.inode)) > self._inode_digits:
                # Widen the inode column for every row so previews stay aligned.
                self._inode_digits = len(str(search_result.inode))
                self.on_resize()
            self._resize_item(new_index)
            await super().append(row.list_item)
            # Fade in rows that land in the viewport; the lazy-load buffer
            # below it is appended silently so long lists stay fast.
            if new_index < self.size.height + int(self.scroll_y):
                motion.fade_in(row.list_item, duration=motion.BASE)

    def _get_list_index_to_show(self) -> int:
        return int(self.size.height) + int(self.scroll_y) + 10

    def _should_add_more(self) -> bool:
        return len(self.children) < self._get_list_index_to_show()

    def on_resize(self) -> None:
        for index in range(len(self._rows)):
            self._resize_item(index)

    def _preview_width(self) -> int:
        if self.size.width <= 0:
            return _FALLBACK_PREVIEW_WIDTH
        return max(1, self.size.width - self._inode_digits - _ROW_CHROME_WIDTH)

    def _resize_item(self, index: int) -> None:
        row = self._rows[index]
        row.inode_label.styles.width = self._inode_digits
        row.label.update(
            render_preview(
                self.search_results[index].line, self._preview_width(), self.highlight
            )
        )
