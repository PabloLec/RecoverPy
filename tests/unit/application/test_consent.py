"""Raw-source export consent: fresh proof at every stage (§15.2, §29.3)."""

import os

import pytest

from recoverpy.lib.application.consent import ExportAttempt
from recoverpy.lib.application.models import SaveStart
from recoverpy.lib.export.models import ExportFormat, SaveKind
from recoverpy.lib.storage.errors import ErrorKind
from recoverpy.lib.storage.topology import Proof, Relation
from tests.helpers_wait import wait_until
from tests.raw_fakes import raw_controller

UNKNOWN = Proof(Relation.UNKNOWN, "u1")
UNKNOWN_2 = Proof(Relation.UNKNOWN, "u2")
SHARED = Proof(Relation.SHARED, "s")
DISJOINT = Proof(Relation.DISJOINT, "d")


def _attempt(proofs, consent):
    sequence = iter(proofs)
    return ExportAttempt(lambda _parent: next(sequence), consent)


@pytest.mark.parametrize(
    ("proofs", "consent", "allowed"),
    [
        ([DISJOINT, DISJOINT], None, [True, True]),
        ([UNKNOWN, UNKNOWN], None, [False, False]),
        ([UNKNOWN, UNKNOWN], "u1", [True, True]),
        ([UNKNOWN, UNKNOWN_2], "u1", [True, False]),  # evidence changed between stages
        ([DISJOINT, UNKNOWN], "u1", [True, False]),  # consent never revives
        ([UNKNOWN, SHARED], "u1", [True, False]),  # SHARED always wins
        ([SHARED, DISJOINT], "s", [False, False]),  # stays stopped
    ],
)
def test_each_stage_needs_fresh_evidence(proofs, consent, allowed):
    attempt = _attempt(proofs, consent)
    assert [attempt.guard(3) is None for _ in proofs] == allowed


def test_refusals_are_typed_and_expose_the_digest_to_confirm():
    attempt = _attempt([SHARED], None)
    assert attempt.guard(3).kind is ErrorKind.SHARED_STORAGE
    attempt = _attempt([UNKNOWN], None)
    assert attempt.guard(3).kind is ErrorKind.CONSENT_REQUIRED
    assert attempt.confirmation == "u1"


posix_only = pytest.mark.skipif(
    os.name == "nt", reason="Windows destination has no pinned directory handle before R07"
)


@pytest.fixture
def raw(tmp_path):
    made = []

    def make(relation):
        controller, probe = raw_controller(tmp_path, relation)
        made.append(controller)
        out = tmp_path / "out"
        out.mkdir(exist_ok=True)
        return controller, probe, out

    yield make
    for controller in made:
        controller.shutdown()
        assert controller.wait_idle(10)


def _save(controller, out, consent=None):
    assert controller.save_selection(str(out), ExportFormat.BINARY, consent=consent) is SaveStart.STARTED
    wait_until(lambda: controller.poll().save_outcome is not None)
    return controller.poll().save_outcome


@posix_only
def test_shared_destination_is_refused_before_anything_is_created(raw):
    controller, _probe, out = raw(Relation.SHARED)
    outcome = _save(controller, out)
    assert outcome.kind is SaveKind.NOT_CREATED and outcome.error.kind is ErrorKind.SHARED_STORAGE
    assert outcome.confirmation is None and list(out.iterdir()) == []
    assert controller.selection.summary().count == 1
    assert _save(controller, out, consent="digest-shared").kind is SaveKind.NOT_CREATED


@posix_only
def test_unknown_destination_needs_the_exact_consent(raw):
    controller, probe, out = raw(Relation.UNKNOWN)
    outcome = _save(controller, out)
    assert outcome.kind is SaveKind.NOT_CREATED and outcome.confirmation == "digest-unknown"
    assert list(out.iterdir()) == []
    assert _save(controller, out, consent="something-else").kind is SaveKind.NOT_CREATED
    saved = _save(controller, out, consent=outcome.confirmation)
    assert saved.kind is SaveKind.SAVED and len(list(out.iterdir())) == 1
    assert len(probe.calls) >= 2 and all(isinstance(fd, int) for _, fd in probe.calls)


@posix_only
def test_disjoint_destination_saves_without_question(raw):
    controller, _probe, out = raw(Relation.DISJOINT)
    assert _save(controller, out).kind is SaveKind.SAVED
