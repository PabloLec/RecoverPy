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
    assert selection.remove((7,)) and selection.summary().version == version + 1
    assert not selection.remove((7,))


def test_same_source_of_another_session_is_never_mixed():
    # Reopening the same image gives a new session: its blocks may differ.
    selection = Selection()
    selection.add(block(1, session=1))
    assert selection.add(block(2, session=2)) is AddResult.OTHER_SOURCE
    assert [b.block_index for b in selection.blocks()] == [1]


def test_byte_budget_is_exact():
    selection = Selection(max_bytes=8, max_blocks=10)
    assert selection.add(block(0)) is AddResult.ADDED
    assert selection.add(block(1)) is AddResult.ADDED  # exactly at the budget
    assert selection.add(block(2, b"x")) is AddResult.OVER_BUDGET
    assert selection.add(block(1, b"yyyyy"), replace=True) is AddResult.OVER_BUDGET
    assert selection.summary().total_bytes == 8


def test_contains_is_scoped_to_the_session():
    selection = Selection()
    selection.add(block(5, session=1))
    assert selection.contains(1, 5)
    assert not selection.contains(2, 5)  # same index of a later session
    assert not selection.contains(1, 6)


def test_block_count_budget_is_exact():
    selection = Selection(max_bytes=100, max_blocks=2)
    assert selection.add(block(0)) is AddResult.ADDED
    assert selection.add(block(1)) is AddResult.ADDED  # exactly at the limit
    assert selection.add(block(2)) is AddResult.OVER_BUDGET
    # Replacing a block does not count as one more.
    assert selection.add(block(1, b"yyyy"), replace=True) is AddResult.ADDED


def test_replacing_counts_only_the_difference_in_bytes():
    selection = Selection(max_bytes=8, max_blocks=10)
    selection.add(block(0))
    selection.add(block(1))
    assert selection.add(block(1, b"zzzz"), replace=True) is AddResult.ADDED  # 8 - 4 + 4
    assert selection.summary().total_bytes == 8


def test_version_moves_by_one_on_each_change_only():
    selection = Selection(max_bytes=8, max_blocks=10)
    versions = [selection.summary().version]

    def step(expected_delta):
        versions.append(selection.summary().version)
        assert versions[-1] - versions[-2] == expected_delta

    changes = [
        (lambda: selection.add(block(0)), 1),
        (lambda: selection.add(block(0)), 0),  # already selected
        (lambda: selection.add(block(0, b"yyyy")), 0),  # conflict, nothing changes
        (lambda: selection.add(block(1, b"x" * 9)), 0),  # over budget
        (lambda: selection.add(block(0, b"yyyy"), replace=True), 1),
        (lambda: selection.remove((0,)), 1),
        (lambda: selection.remove((0,)), 0),
        (selection.clear, 0),  # already empty
        (lambda: selection.add(block(2)), 1),
        (selection.clear, 1),
    ]
    for change, delta in changes:
        change()
        step(delta)


def test_several_blocks_are_added_all_or_none():
    selection = Selection(max_bytes=100, max_blocks=3)
    assert selection.add_all([block(1), block(2)]) is AddResult.ADDED
    assert selection.add_all([block(1), block(2)]) is AddResult.ALREADY_SELECTED
    assert selection.add_all([]) is AddResult.ALREADY_SELECTED
    for refused, reason in (
        ([block(2), block(3), block(4)], AddResult.OVER_BUDGET),
        ([block(3), block(2, b"y" * 4)], AddResult.CONFLICT),
        ([block(3, session=2)], AddResult.OTHER_SOURCE),
    ):
        before = selection.summary()
        assert selection.add_all(refused) is reason
        assert selection.summary() == before
    replaced = [block(2, b"y" * 9), block(3)]
    assert selection.add_all(replaced, replace=True) is AddResult.ADDED
    summary = selection.summary()
    assert (summary.version, summary.count, summary.total_bytes) == (2, 3, 4 + 9 + 4)
    assert selection.remove((3, 1, 8)) and not selection.remove((3, 1, 8))
    assert [b.block_index for b in selection.blocks()] == [2]
    assert selection.summary().total_bytes == 9


def test_the_room_left_counts_bytes_blocks_and_the_session():
    selection = Selection(max_bytes=40, max_blocks=5)
    assert selection.room(4, 1) == 5 and selection.room(10, 1) == 4
    selection.add_all([block(1), block(2)])
    assert selection.room(4, 1) == 3 and selection.room(16, 1) == 2
    assert selection.room(4, 2) == 5  # the blocks of another session leave first
