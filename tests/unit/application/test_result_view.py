"""What the user chose to see, compared with the whole list sorted out at once."""

import random

from recoverpy.lib.application.result_view import ResultView
from recoverpy.lib.search.models import MAX_PAGE_SIZE, Hit, RetentionBudget
from recoverpy.lib.search.result_pipe import ResultPipe
from recoverpy.lib.text.text_processing import UTF8, TextForm


def hit(index, preview, before=0):
    return Hit(index * 512 + before, index, index * 512, preview)


def fill(pipe, hits):
    for each in hits:
        pipe.put(each)
        pipe.drain()


def shown(view):
    page = view.page(0)
    rows = list(page.rows)
    while len(rows) < page.total:
        page = view.page(page.number + 1)
        rows += page.rows
    return [(row.hit.block_index, row.copies) for row in rows]


def test_any_filter_and_grouping_match_the_whole_list_sorted_out_at_once():
    rng = random.Random(3807)
    texts = ["Host = db", "host = web", "PORT = 80 db", "", "Été db"]
    for _ in range(150):
        pipe, hits = ResultPipe(), []
        view = ResultView(pipe, UTF8, 512)
        words, grouped = "", False
        for _ in range(rng.randrange(1, 25)):
            step = rng.randrange(3)
            if step == 0:
                new = [hit(len(hits) + n, rng.choice(texts).encode()) for n in range(rng.randrange(40))]
                hits += new
                fill(pipe, new)
            elif step == 1:
                words, grouped = rng.choice(["", " db ", "DB host", "été", "none"]), rng.random() < 0.5
                view.show(words, grouped=grouped)
            view.advance(rng.randrange(1, 60))
        while view.page(0).examined < len(hits):
            view.advance(7)
        kept = [h for h in hits
                if all(w in h.preview.decode().casefold() for w in words.casefold().split())]
        expected = [(h.block_index, 1) for h in kept]
        if grouped:
            counts = {}
            for h in kept:
                first, count = counts.get(h.preview, (h.block_index, 0))
                counts[h.preview] = (first, count + 1)
            expected = list(counts.values())
        assert shown(view) == expected


def test_rows_only_grow_within_a_version():
    pipe = ResultPipe()
    view = ResultView(pipe, UTF8, 512)
    fill(pipe, [hit(0, b"a"), hit(1, b"b")])
    view.advance()
    before = view.page(0)
    fill(pipe, [hit(2, b"a")])
    view.advance()
    assert view.page(0).version == before.version
    assert view.page(0).rows[:2] == before.rows
    view.show("", grouped=False)  # nothing changed
    assert view.page(0).version == before.version
    view.show("", grouped=True)
    assert view.page(0).version != before.version and view.page(0).rows == ()


def test_the_same_bytes_found_elsewhere_in_the_text_are_not_a_copy():
    pipe = ResultPipe()
    view = ResultView(pipe, UTF8, 512)
    view.show("", grouped=True)
    fill(pipe, [hit(0, b"abab"), hit(1, b"abab", before=2), hit(2, b"abab")])
    view.advance()
    assert shown(view) == [(0, 2), (1, 1)]


def test_copies_are_recognized_whatever_surrounds_their_block():
    pipe = ResultPipe()
    view = ResultView(pipe, UTF8, 512)
    view.show("", grouped=True)
    text = b"key = value".ljust(512, b"\0")
    fill(pipe, [
        Hit(0, 0, 0, text[:256]),  # at the start of the source, nothing is before
        Hit(5 * 512, 5, 5 * 512 - 4, b"any " + text[:256]),
        Hit(9 * 512, 9, 9 * 512 - 4, b"\0\0\0\0" + text + b"next file"),
        Hit(12 * 512, 12, 12 * 512, text + b"another next file"),
    ])
    view.advance()
    assert shown(view) == [(0, 2), (9, 2)]


def test_the_filter_reads_the_encoding_and_parity_of_the_match():
    pipe = ResultPipe()
    view = ResultView(pipe, TextForm("utf-16-le", 2), 512)
    text = "mot de passe".encode("utf-16-le")
    fill(pipe, [hit(0, b"\0" + text, before=1), hit(1, text)])
    view.show("PASSE", grouped=False)
    view.advance()
    assert shown(view) == [(0, 1), (1, 1)]


def test_pages_and_a_released_lot():
    size = MAX_PAGE_SIZE + 5
    pipe = ResultPipe(RetentionBudget(max_items=size))
    view = ResultView(pipe, UTF8, 512)
    fill(pipe, [hit(n, b"x") for n in range(size)])
    view.advance()
    assert [len(view.page(n).rows) for n in range(3)] == [MAX_PAGE_SIZE, 5, 0]
    version = view.page(0).version
    pipe._limit = True  # as while the scan waits for room
    assert pipe.discard_lot(0, confirmed=True)
    view.advance()
    assert view.page(0).version != version and view.page(0).total == 0
    fill(pipe, [hit(9999, b"next lot")])
    view.advance()
    assert shown(view) == [(9999, 1)]
