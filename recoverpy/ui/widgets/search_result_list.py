"""A Textual ListView widget consuming an asyncio Queue"""

from __future__ import annotations

from asyncio import Lock, Queue, sleep

from textual.widgets import ListView

from recoverpy.log.logger import log
from recoverpy.models.search_result import SearchResult
from recoverpy.ui import motion

# Cells reserved around the preview text besides the inode digits: row accent
# bar (1), row padding (2), gap after the inode column (2) and scrollbar (1).
_ROW_CHROME_WIDTH = 6
_MIN_INODE_DIGITS = 5
_FALLBACK_PREVIEW_WIDTH = 200


class SearchResultList(ListView):
    def __init__(self, *children, **kwargs) -> None:  # type: ignore
        super().__init__(*children, **kwargs)
        self.lock = Lock()
        self.search_results: list[SearchResult] = []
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

    async def _append(self, search_result: SearchResult) -> None:
        log.debug(f"search_result_list - Appending inode {search_result.inode}")
        search_result.create_list_item()

        if not search_result.list_item:
            log.error(
                f"search_result_list - Search result {search_result.inode} has no list item"
            )
            return

        async with self.lock:
            self.search_results.append(search_result)
            new_index = len(self.search_results) - 1
            if len(str(search_result.inode)) > self._inode_digits:
                # Widen the inode column for every row so previews stay aligned.
                self._inode_digits = len(str(search_result.inode))
                self.on_resize()
            self._resize_item(new_index)
            await super().append(search_result.list_item)
            # Fade in rows that land in the viewport; the lazy-load buffer
            # below it is appended silently so long lists stay fast.
            if new_index < self.size.height + int(self.scroll_y):
                motion.fade_in(search_result.list_item, duration=motion.BASE)

    def _get_list_index_to_show(self) -> int:
        return int(self.size.height) + int(self.scroll_y) + 10

    def _should_add_more(self) -> bool:
        return len(self.children) < self._get_list_index_to_show()

    def on_resize(self) -> None:
        for index in range(len(self.children)):
            self._resize_item(index)

    def _preview_width(self) -> int:
        if self.size.width <= 0:
            return _FALLBACK_PREVIEW_WIDTH
        return max(1, self.size.width - self._inode_digits - _ROW_CHROME_WIDTH)

    def _resize_item(self, index: int) -> None:
        search_result = self.search_results[index]
        if search_result.inode_label is not None:
            search_result.inode_label.styles.width = self._inode_digits
        if search_result.label is None:
            return
        search_result.label.update(
            search_result.render_preview(self._preview_width(), self.highlight)
        )
