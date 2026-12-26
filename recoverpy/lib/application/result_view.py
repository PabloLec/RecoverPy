"""What the user looks at among the retained results: all, some, or one per text.

A disk often holds the same text many times. The view keeps the results that
contain every word of a filter, whatever their case, and can show identical
ones as one row that counts them. Only the block of each result is compared:
its neighbours may belong to other files. It is owned by the UI thread and follows the
pipe a bounded number of results at a time: neither a new filter nor fifty
thousand results may freeze the interface.
"""

from __future__ import annotations

from recoverpy.lib.search.models import MAX_PAGE_SIZE, Hit, ResultRow, ViewPage
from recoverpy.lib.search.result_pipe import ResultPipe
from recoverpy.lib.text.text_processing import TextForm

_STEP = 1000  # results examined at each poll: about 10 ms at worst


class ResultView:
    def __init__(self, pipe: ResultPipe, form: TextForm, block_size: int) -> None:
        self._pipe = pipe
        self._block_size = block_size
        self._form = form
        self._words: tuple[str, ...] = ()
        self._grouped = False
        self._version = 0
        self._restart(pipe.retention_epoch)

    def _restart(self, epoch: int) -> None:
        self._epoch = epoch
        self._version += 1
        self._examined = 0
        self._hits: list[Hit] = []
        self._copies: list[int] = []
        self._row_of: dict[tuple[bytes, int], int] = {}

    def show(self, words: str, *, grouped: bool) -> None:
        """Start again with these words and this grouping, if they changed."""
        wanted = tuple(words.casefold().split())
        if (wanted, grouped) != (self._words, self._grouped):
            self._words, self._grouped = wanted, grouped
            self._restart(self._epoch)

    def advance(self, limit: int = _STEP) -> None:
        """Examine at most `limit` more results."""
        epoch, hits = self._pipe.since(self._epoch, self._examined, limit)
        if epoch != self._epoch:
            self._restart(epoch)
            return
        self._examined += len(hits)
        for hit in hits:
            if self._matches(hit):
                self._add(hit)

    def _matches(self, hit: Hit) -> bool:
        if not self._words:
            return True
        form = self._form.aligned_to(hit.offset)
        text = form.decode(hit.preview, hit.preview_offset, "replace")[1].casefold()
        return all(word in text for word in self._words)

    def _add(self, hit: Hit) -> None:
        if self._grouped:
            row = self._row_of.setdefault(self._own_text(hit), len(self._hits))
            if row < len(self._hits):
                self._copies[row] += 1
                return
        self._hits.append(hit)
        self._copies.append(1)

    def _own_text(self, hit: Hit) -> tuple[bytes, int]:
        """What was read around the match in its block, and where the match is."""
        block = hit.block_index * self._block_size
        start = max(block, hit.preview_offset)
        end = block + self._block_size
        text = hit.preview[start - hit.preview_offset : end - hit.preview_offset]
        return text, hit.offset - start

    def page(self, number: int) -> ViewPage:
        start, end = number * MAX_PAGE_SIZE, (number + 1) * MAX_PAGE_SIZE
        return ViewPage(
            version=self._version,
            number=number,
            rows=tuple(map(ResultRow, self._hits[start:end], self._copies[start:end])),
            total=len(self._hits),
            examined=self._examined,
        )
