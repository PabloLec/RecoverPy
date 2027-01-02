from datetime import datetime

import pytest

from recoverpy.lib.export.models import ExportFormat, SelectedBlock
from recoverpy.lib.export.policy import (
    ExportRefused,
    is_portable_basename,
    output_name,
    render,
)
from recoverpy.lib.text.text_processing import TextForm


def block(index, data, size=4):
    return SelectedBlock(1, "image-1-1", index, index * size, data)


def test_text_export_reads_consecutive_blocks_as_one_text():
    # "é" and the line "abé=1" are cut between the two blocks.
    blocks = [block(1, b"\xa9=1\xff"), block(0, b"\nab\xc3"), block(3, b"\x1bc\x00d")]
    assert render(blocks, ExportFormat.TEXT) == "\nabé=1\n\x1bc\x00d".encode()


def test_text_export_leaves_out_the_zeros_after_the_end_of_a_file():
    blocks = [block(0, b"text"), block(1, b"\n\0\0\0"), block(2, bytes(4)), block(4, bytes(4))]
    assert render(blocks, ExportFormat.TEXT) == b"text\n"
    with pytest.raises(ExportRefused):
        render(blocks[2:], ExportFormat.TEXT)


def test_binary_export_is_exact_and_needs_contiguity():
    blocks = [block(1, b"\x00\x01\x02\x03"), block(0, b"\xff\xfe\r\n"), block(2, b"\x00\x00")]
    assert render(blocks, ExportFormat.BINARY) == b"\xff\xfe\r\n\x00\x01\x02\x03\x00\x00"
    with pytest.raises(ExportRefused):
        render([block(0, b"aaaa"), block(2, b"cccc")], ExportFormat.BINARY)
    with pytest.raises(ExportRefused):
        render([], ExportFormat.TEXT)


def test_generated_names_are_portable_and_unique_by_token():
    now = datetime(2026, 12, 7, 9, 5, 3)
    assert output_name(ExportFormat.TEXT, now, "0a1b2c3d") == "recoverpy-20261207-090503-0a1b2c3d.txt"
    assert output_name(ExportFormat.BINARY, now, "0a1b2c3d").endswith(".bin")
    first, second = (output_name(ExportFormat.TEXT, now) for _ in range(2))
    assert first != second
    with pytest.raises(ValueError):
        output_name(ExportFormat.TEXT, now, "../x")
    assert is_portable_basename(output_name(ExportFormat.TEXT, now))


@pytest.mark.parametrize(
    "name",
    ["", ".", "..", "a/b", "a\\b", "a:b", "x\x00", "x\x1b", "CON", "con.txt", "LPT1.bin",
     "COM¹", "CONIN$", "name.", "name ", 'a"b', "a*b"],
)
def test_unsafe_basenames_are_refused(name):
    assert not is_portable_basename(name)


def test_text_export_reads_each_block_with_its_encoding():
    utf16 = TextForm("utf-16-le", 2, 1)  # found by a UTF-16 match at an odd offset
    blocks = [
        SelectedBlock(1, "image-1-1", 0, 0, b"\x00" + "été".encode("utf-16-le") + b"\x00", form=utf16),
        SelectedBlock(1, "image-1-1", 1, 8, b"\xe9t\xe9", form=TextForm("cp1252")),
    ]
    assert render(blocks, ExportFormat.TEXT) == "été\nété".encode()
    # The binary export is the same exact bytes whatever the encoding.
    assert render(blocks, ExportFormat.BINARY) == blocks[0].data + blocks[1].data
