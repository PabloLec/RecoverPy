"""Finding the blocks of text around one, on small disks written by hand."""

import random
import zlib

import pytest

from recoverpy.lib.application.surroundings import BlockReader, find_surroundings
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.text.text_processing import UTF8, TextForm

SIZE = 64
EMPTY = bytes(SIZE)
NOISE = random.Random(4).randbytes(SIZE)
FULL = (b"a line of a configuration file\n" * 3)[:SIZE]
END = b"the last line\n".ljust(SIZE, b"\0")


class Disk:
    def __init__(self, blocks, bad=(), kind=ErrorKind.READ_ERROR):
        self.data, self.bad, self.kind = b"".join(blocks), set(bad), kind
        self.count = -(-len(self.data) // SIZE)
        self.reads = []

    def read(self, first, count):
        assert 0 <= first and count > 0 and first + count <= self.count
        self.reads.append((first, count))
        if self.bad & set(range(first, first + count)):
            raise StorageError(self.kind, Stage.READ)
        return self.data[first * SIZE : (first + count) * SIZE]


def around(disk, index, form=UTF8, max_blocks=1000):
    data = disk.data[index * SIZE : (index + 1) * SIZE]
    found = find_surroundings(BlockReader(disk.read, SIZE, disk.count), index, data, form, max_blocks)
    expected = disk.data[found.first * SIZE : (found.first + len(found.blocks)) * SIZE]
    assert b"".join(found.blocks) == expected
    return found


def span(found):
    return found.first, found.first + len(found.blocks) - 1


@pytest.mark.parametrize("index", [2, 40, 81, 82])
def test_a_whole_file_is_found_from_any_of_its_blocks(index):
    disk = Disk([NOISE, EMPTY, *[FULL] * 80, END, EMPTY, FULL])
    found = around(disk, index)
    assert span(found) == (2, 82)
    assert not found.limited and not found.unreadable


def test_the_end_of_another_file_is_a_boundary_on_both_sides():
    disk = Disk([FULL, END, FULL, FULL, END, FULL, END])
    assert [span(around(disk, index)) for index in (1, 2, 3, 4, 5)] == [
        (0, 1), (2, 4), (2, 4), (2, 4), (5, 6),
    ]


def test_binary_content_is_a_boundary():
    assert span(around(Disk([NOISE, FULL, FULL, NOISE]), 1)) == (1, 2)


@pytest.mark.parametrize("block", [EMPTY, NOISE])
def test_nothing_is_followed_from_a_block_that_is_not_text(block):
    disk = Disk([FULL, block, FULL])
    assert span(around(disk, 1)) == (1, 1)
    assert disk.reads == []


def test_the_edges_of_the_source_end_the_search():
    assert span(around(Disk([FULL] * 30), 11)) == (0, 29)
    assert span(around(Disk([FULL, FULL, b"short"]), 0)) == (0, 2)
    assert span(around(Disk([FULL]), 0)) == (0, 0)


@pytest.mark.parametrize("maximum", [1, 2, 3, 7, 30])
def test_the_number_of_blocks_is_bounded_and_said(maximum):
    found = around(Disk([FULL] * 200), 100, max_blocks=maximum)
    assert len(found.blocks) == maximum and found.limited
    assert found.first <= 100 < found.first + maximum


def test_a_file_that_fits_exactly_is_not_limited():
    found = around(Disk([EMPTY, *[FULL] * 6, END, EMPTY]), 1, max_blocks=7)
    assert span(found) == (1, 7) and not found.limited


def test_an_unreadable_block_ends_the_search_right_before_it():
    disk = Disk([FULL] * 60, bad={3, 50})
    found = around(disk, 20)
    assert span(found) == (4, 49)
    assert found.unreadable and not found.limited


def test_other_errors_are_not_hidden():
    with pytest.raises(StorageError):
        around(Disk([FULL] * 9, bad={6}, kind=ErrorKind.SOURCE_CHANGED), 4)


@pytest.mark.parametrize(("codec", "unit"), [("utf-8", 1), ("utf-16-le", 2), ("utf-16-be", 2)])
@pytest.mark.parametrize("shift", [0, 1])
def test_letters_cut_between_two_blocks_are_text(codec, unit, shift):
    text = "Привет, мир — un café à la carte €\n" * 12
    body = b"\0" * shift + text.encode(codec)
    padding = bytes(-len(body) % SIZE + SIZE)
    disk = Disk([EMPTY, body + padding])
    last = (len(body) - 1) // SIZE + 1
    assert span(around(disk, 4, TextForm(codec, unit, shift % unit))) == (1, last)


def test_ascii_in_utf16_big_endian_starts_with_a_zero_and_is_text():
    body = ("key = value\n" * 20).encode("utf-16-be")
    disk = Disk([EMPTY, body.ljust(-(-len(body) // SIZE) * SIZE, b"\0"), EMPTY])
    assert span(around(disk, 2, TextForm("utf-16-be", 2))) == (1, -(-len(body) // SIZE))


FORMS = [TextForm("cp1252"), TextForm("utf-16-le", 2), TextForm("utf-16-be", 2)]


def sectors(data):
    data = data.ljust(-(-len(data) // 512) * 512, b"\0")
    return [data[start : start + 512] for start in range(0, len(data), 512)]


def span_on_a_disk(blocks, index, form):
    data = b"".join(blocks)
    reader = BlockReader(lambda first, count: data[first * 512 : (first + count) * 512], 512, len(blocks))
    return span(find_surroundings(reader, index, blocks[index], form, 1000))


@pytest.mark.parametrize("form", FORMS, ids=lambda form: form.codec)
def test_compressed_data_is_not_text_where_any_byte_is_a_letter(form):
    # Found on a USB stick: what a deleted file leaves in the last cluster of
    # another one came with it.
    letters = random.Random(5)
    words = " ".join(str(letters.random()) for _ in range(40_000)).encode()
    noise = sectors(zlib.compress(words, 9))[:-1]
    text = sectors(("Une ligne accentuée, déjà.\r\n" * 90).encode(form.codec))
    disk = [*noise, *text, *noise]
    first = len(noise)
    assert len(noise) > 500
    assert span_on_a_disk(disk, first, form) == (first, first + len(text) - 1)
    for index in range(first):  # none of them alone
        assert span_on_a_disk([noise[index], text[0], text[-1]], 1, form) == (1, 2)


@pytest.mark.parametrize("form", FORMS[1:], ids=lambda form: form.codec)
@pytest.mark.parametrize("line", ["une ligne accentuée\n", "这是一个被删除的文件。\n"])
def test_a_utf8_neighbour_is_not_part_of_a_utf16_file(form, line):
    neighbour = sectors(b"another file, in UTF-8: caf\xc3\xa9\n" * 60)[:-1]
    text = sectors((line * 100).encode(form.codec))
    disk = [*neighbour, *text, *neighbour]
    first = len(neighbour)
    assert span_on_a_disk(disk, first + 1, form) == (first, first + len(text) - 1)
