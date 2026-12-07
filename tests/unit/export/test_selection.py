from recoverpy.lib.export.models import AddResult, SelectedBlock
from recoverpy.lib.export.selection import Selection


def block(index, data=b"x" * 4, session=1, source="image-1-1"):
    return SelectedBlock(session, source, index, index * 4, data)


def test_add_dedup_conflict_and_explicit_replace():
    selection = Selection()
    assert selection.add(block(1)) is AddResult.ADDED
    assert selection.add(block(1)) is AddResult.ALREADY_SELECTED
    assert selection.add(block(1, b"yyyy")) is AddResult.CONFLICT
    assert selection.blocks()[0].data == b"x" * 4
    assert selection.add(block(1, b"yyyy"), replace=True) is AddResult.ADDED
    assert selection.blocks()[0].data == b"yyyy"
    assert selection.summary().count == 1 and selection.summary().total_bytes == 4


def test_blocks_of_another_source_are_never_mixed():
    selection = Selection()
    selection.add(block(1))
    assert selection.add(block(2, session=2, source="image-2-1")) is AddResult.OTHER_SOURCE


def test_budget_refusal_purges_nothing():
    selection = Selection(max_bytes=8, max_blocks=3)
    assert selection.add(block(0)) is AddResult.ADDED
    assert selection.add(block(1)) is AddResult.ADDED
    assert selection.add(block(2)) is AddResult.OVER_BUDGET
    assert [b.block_index for b in selection.blocks()] == [0, 1]
    selection = Selection(max_bytes=100, max_blocks=1)
    selection.add(block(0))
    assert selection.add(block(1)) is AddResult.OVER_BUDGET


def test_nul_only_block_is_a_valid_selection_and_order_is_by_offset():
    selection = Selection()
    selection.add(block(3, b"\0\0\0\0"))
    selection.add(block(2, b"\xff\xfe\0\0"))
    summary = selection.summary()
    assert [b.block_index for b in selection.blocks()] == [2, 3]
    assert summary.contiguous and summary.total_bytes == 8
    selection.add(block(7))
    assert not selection.summary().contiguous
    version = selection.summary().version
    assert selection.remove(7) and selection.summary().version == version + 1
    assert not selection.remove(7)
