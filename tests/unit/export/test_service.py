from datetime import datetime

from recoverpy.lib.export.contracts import WriteReport
from recoverpy.lib.export.models import ExportFormat, SaveKind, SelectedBlock
from recoverpy.lib.export.service import MAX_NAME_ATTEMPTS, ExportService
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError

BLOCKS = [SelectedBlock(1, "image-1-1", 0, 0, b"abcd")]


class Scripted:
    def __init__(self, *reports):
        self.reports = list(reports)
        self.names = []

    def write_new(self, directory, name, data, cancelled, guard=None):
        self.names.append(name)
        return self.reports.pop(0)


def service(destination):
    tokens = iter(f"{i:08x}" for i in range(100))
    return ExportService(destination, clock=lambda: datetime(2026, 1, 1), token=lambda: next(tokens))


def save(destination, **kwargs):
    return service(destination).save("/d", BLOCKS, ExportFormat.BINARY, selection_version=3, **kwargs)


def test_outcome_kinds():
    error = StorageError(ErrorKind.OUTPUT_ERROR, Stage.EXPORT)
    cases = [
        (WriteReport(True, 4, "/d/x"), SaveKind.SAVED),
        (WriteReport(True, 4, "/d/x", error), SaveKind.COMPLETE_UNCONFIRMED),
        (WriteReport(True, 4, None, error), SaveKind.COMPLETE_UNCONFIRMED),
        (WriteReport(True, 2, "/d/x", error), SaveKind.PARTIAL),
        (WriteReport(True, 0, "/d/x", error), SaveKind.PARTIAL),
        (WriteReport(False, 0, None, error), SaveKind.NOT_CREATED),
    ]
    for report, kind in cases:
        outcome = save(Scripted(report))
        assert outcome.kind is kind
        assert (outcome.expected, outcome.selection_version) == (4, 3)
        if kind is not SaveKind.SAVED:
            assert outcome.kind is not SaveKind.SAVED


def test_name_collision_retries_with_a_new_name_then_gives_up():
    destination = Scripted(WriteReport(False, 0, None, collision=True), WriteReport(True, 4, "/d/y"))
    outcome = save(destination)
    assert outcome.kind is SaveKind.SAVED and len(set(destination.names)) == 2
    destination = Scripted(*[WriteReport(False, 0, None, collision=True)] * MAX_NAME_ATTEMPTS)
    outcome = save(destination)
    assert outcome.kind is SaveKind.NOT_CREATED and outcome.error is not None


def test_cancel_before_creation_creates_nothing():
    destination = Scripted()
    outcome = save(destination, cancelled=lambda: True)
    assert outcome.kind is SaveKind.NOT_CREATED and destination.names == []
    assert outcome.error is not None and outcome.error.kind is ErrorKind.CANCELLED
