"""One export attempt against a raw source: proof at every stage, targeted consent.

The destination calls the guard just before the exclusive create and again
before the first byte (§15.2, §29.3). Each call takes a fresh proof:
- SHARED stops the attempt for good, whatever was consented;
- DISJOINT proceeds;
- UNKNOWN proceeds only with a consent given for that exact evidence digest.
A proof whose digest differs from the consent retires the consent: it never
revives later in the same attempt, even if the old evidence comes back.
"""

from __future__ import annotations

from collections.abc import Callable
from threading import Lock

from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.topology import Proof, Relation


class ExportAttempt:
    def __init__(self, prove: Callable[[int | None], Proof], consent: str | None) -> None:
        self._prove = prove
        self._consent = consent
        self._lock = Lock()
        self._stopped = False
        self.last: Proof | None = None

    def guard(self, parent: int | None) -> StorageError | None:
        proof = self._prove(parent)
        with self._lock:
            self.last = proof
            if self._stopped:
                return StorageError(ErrorKind.CONSENT_REQUIRED, Stage.EXPORT, detail="stopped")
            if self._consent is not None and self._consent != proof.digest:
                self._consent = None
            if proof.relation is Relation.SHARED:
                self._stopped = True
                return StorageError(ErrorKind.SHARED_STORAGE, Stage.EXPORT)
            if proof.relation is Relation.UNKNOWN and self._consent is None:
                self._stopped = True
                return StorageError(ErrorKind.CONSENT_REQUIRED, Stage.EXPORT)
            return None

    @property
    def confirmation(self) -> str | None:
        """Digest to show the user when the attempt stopped for a consent."""
        last = self.last
        return last.digest if last is not None and last.relation is Relation.UNKNOWN else None
