"""Targeted mutation campaign on the real v3 code (reference §28).

    uv run python scripts/qualification/mutation_campaign.py [--only S01,R03]

Each mutant replaces one exact source anchor by a plausible mistake (a
removed guard, a boundary moved by one, a check made too weak). The campaign
copies the tracked files to a private temporary folder, checks that every
test suite passes there unmutated (baseline), then applies one mutant at a
time to the copy and runs the suite of its family:

- KILLED: the suite fails, so a test sees the mistake;
- SURVIVED: the suite passes with the mistake: a missing test;
- TIMEOUT: not qualified, to investigate (never counted as killed).

The repository is never modified and no mutant is ever committed. A missing
anchor stops the campaign: the catalogue must follow the code.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TIMEOUT = 300

SUITES = {
    "scanner": ["tests/unit/search"],
    "storage": ["tests/unit/storage"],
    "export": ["tests/unit/export", "tests/unit/application", "tests/contract"],
    "wire": ["tests/unit/platforms/windows"],
    "attest": ["tests/unit/test_native_attest.py"],
}


@dataclass(frozen=True)
class Mutant:
    id: str
    suite: str
    path: str
    old: str
    new: str
    mistake: str


SCANNER = "recoverpy/lib/search/scanner.py"
READER = "recoverpy/lib/storage/reader.py"
GEOMETRY = "recoverpy/lib/storage/geometry.py"
HEALTH = "recoverpy/lib/storage/health.py"
SELECTION = "recoverpy/lib/export/selection.py"
POLICY = "recoverpy/lib/export/policy.py"
SERVICE = "recoverpy/lib/export/service.py"
REGULAR = "recoverpy/lib/platforms/regular.py"
POSIX = "recoverpy/lib/platforms/posix.py"
WIRE = "recoverpy/lib/platforms/windows/wire.py"
ATTEST = "scripts/qualification/native/attest.py"

CATALOGUE = (
    # ------------------------------------------------------------ scanner (S)
    Mutant("S01", "scanner", SCANNER, "cursor = (block + 1) * block_size",
           "cursor = start + 1", "several hits listed for one block"),
    Mutant("S02", "scanner", SCANNER,
           "        window = plan.read(read_exact, position, end)\n",
           "        commit(end)\n        window = plan.read(read_exact, position, end)\n",
           "frontier committed before the chunk was read and its hits admitted"),
    Mutant("S03", "scanner", SCANNER,
           "hi = min(self.size, end + max(len(self.query.anchor) - 1, self.after - 1, 0))",
           "hi = min(self.size, end)", "a match across a chunk boundary is missed"),
    Mutant("S04", "scanner", SCANNER, "lo = max(0, position - self.before)", "lo = position",
           "no preview context before a match at the start of a chunk"),
    Mutant("S05", "scanner", SCANNER, "if found < 0 or found + self._origin >= end:",
           "if found < 0 or found + self._origin > end:",
           "a match starting at the chunk end is owned twice"),
    Mutant("S06", "scanner", SCANNER, "if hi - lo > MAX_LOGICAL_READ:", "if False:",
           "a scan window above the read budget is requested"),
    Mutant("S07", "scanner", SCANNER,
           "if type(data) is not bytes or len(data) != hi - lo:", "if type(data) is not bytes:",
           "a short or empty window is scanned as if complete"),
    Mutant("S08", "scanner", SCANNER, "        return self._group_ok", "        return True",
           "a multi-line query matches without its other lines"),
    Mutant("S09", "scanner", SCANNER,
           "cursor = max(position, (last_block + 1) * block_size)", "cursor = position",
           "a block already listed in the previous chunk is listed again"),
    # ------------------------------------------------- reader and geometry (R)
    Mutant("R01", "storage", GEOMETRY, "if exact and length > left:", "if False:",
           "an exact read past the end is clipped instead of refused"),
    Mutant("R02", "storage", GEOMETRY, "return type(value) is int and 0 <= value <= maximum",
           "return isinstance(value, int) and 0 <= value <= maximum", "a bool accepted as an offset"),
    Mutant("R03", "storage", READER,
           "            if raw:\n                raise _short(",
           "            if False:\n                raise _short(",
           "a raw short transfer is stitched"),
    Mutant("R04", "storage", READER, "    if not data:\n", "    if False:\n",
           "zero bytes inside the size taken as a normal end"),
    Mutant("R05", "storage", GEOMETRY,
           "hi = (end + alignment - 1) // alignment * alignment",
           "hi = end", "the last transfer of a raw read is not aligned"),
    Mutant("R06", "storage", GEOMETRY,
           "limit = MAX_NATIVE_TRANSFER // alignment * alignment",
           "limit = 2 * MAX_NATIVE_TRANSFER", "one transfer above the native limit"),
    Mutant("R07", "storage", READER, "if not raw and view.alignment != 1:", "if False:",
           "an aligned raw view read with the ordinary-file strategy"),
    Mutant("R08", "storage", GEOMETRY,
           "if any(x % self.alignment for x in (self.parent_size, self.base, self.size)):",
           "if False:", "an unaligned raw view accepted"),
    Mutant("R09", "storage", READER,
           "        checkpoint()\n        data = _checked(", "        data = _checked(",
           "no stop checkpoint before each transfer"),
    Mutant("R10", "storage", GEOMETRY, "return min(99, (100 * frontier) // size)",
           "return min(100, (100 * frontier) // size)", "100 % shown without a completion"),
    Mutant("R11", "storage", GEOMETRY,
           "if self.base > self.parent_size or self.size > self.parent_size - self.base:",
           "if self.base > self.parent_size:", "a view running past its parent"),
    # ---------------------------------------------------------- health (G)
    Mutant("G01", "storage", HEALTH,
           "if current.identity != baseline.identity or current.version != baseline.version:",
           "if current.identity != baseline.identity:", "a version change goes unnoticed"),
    Mutant("G02", "storage", HEALTH,
           "if state is HealthState.VALID or self._state is not HealthState.VALID:",
           "if state is HealthState.VALID:", "a second invalidation bumps the epoch again"),
    Mutant("G03", "storage", HEALTH,
           "    except OSError:\n        return HealthState.PROOF_LOST",
           "    except OSError:\n        return HealthState.VALID",
           "a failed observation keeps the source valid"),
    Mutant("G04", "storage", HEALTH, "self._bytes_since_check >= BYTES_THRESHOLD and elapsed",
           "self._bytes_since_check > BYTES_THRESHOLD * 2 and elapsed",
           "the byte-count check cadence is too lax"),
    Mutant("G05", "storage", HEALTH,
           "        if self._state is not HealthState.VALID:\n            return self.record(self._state)",
           "        if False:\n            return self.record(self._state)",
           "an invalidated source observed again (and maybe re-validated)"),
    # ---------------------------------------------- selection and export (E)
    Mutant("E01", "export", SELECTION,
           "if (first.session_id, first.source_id) != (block.session_id, block.source_id):",
           "if first.source_id != block.source_id:", "blocks of two sessions mixed"),
    Mutant("E02", "export", SELECTION,
           "            if not replace:\n                return AddResult.CONFLICT\n", "",
           "different bytes replace a selected block without consent"),
    Mutant("E03", "export", SELECTION, "> self._max_bytes or count > self._max_blocks",
           "> self._max_bytes + 1 or count > self._max_blocks", "selection byte budget exceeded"),
    Mutant("E04", "export", SELECTION,
           "return block is not None and block.session_id == session_id",
           "return block is not None", "a block of an old session looks selected"),
    Mutant("E05", "export", POLICY, "if any(a.end != b.offset for a, b in pairwise(ordered)):",
           "if False:", "non-contiguous blocks concatenated into one binary file"),
    Mutant("E06", "export", SERVICE, "elif report.written < len(data):", "elif False:",
           "a partial file reported as saved"),
    Mutant("E07", "export", SERVICE, "        if report.collision:\n            report = WriteReport(",
           "        if False:\n            report = WriteReport(", "every name taken, yet no error"),
    Mutant("E08", "export", REGULAR, "elif (refused := may_write()) is not None:",
           "elif (refused := None) is not None:", "the last guard before the first byte skipped"),
    Mutant("E09", "export", REGULAR, "            if error is None:\n                sync(fd)",
           "            if False:\n                sync(fd)", "a written file never synced"),
    Mutant("E10", "export", REGULAR, "if confirmed_path is None and error is None:", "if False:",
           "an unconfirmed output reported as saved"),
    Mutant("E11", "export", REGULAR, "    | os.O_EXCL\n", "",
           "an existing file can be opened and overwritten"),
    Mutant("E12", "export", POSIX,
           "        if cancelled():\n            return StorageError(ErrorKind.CANCELLED, Stage.EXPORT)",
           "        if False:\n            return StorageError(ErrorKind.CANCELLED, Stage.EXPORT)",
           "a cancelled save still creates its file"),
    # ------------------------------------------------------ Windows wire (W)
    Mutant("W01", "wire", WIRE, "0 <= returned <= min(len(buffer), CAP)", "0 <= returned <= CAP",
           "returned bytes beyond the buffer trusted"),
    Mutant("W02", "wire", WIRE, 'need(count <= (len(body) - head) // stride, "reply count")',
           'need(True, "reply count")', "a declared count above the reply parsed"),
    Mutant("W03", "wire", WIRE, "and 0 < length <= size - start", "and 0 <= length <= size - start",
           "an empty extent accepted"),
    Mutant("W04", "wire", WIRE, "and start % alignment == 0\n", "and True\n",
           "an unaligned extent accepted"),
    Mutant("W05", "wire", WIRE, 'need(guid.int != 0 and guid not in ids, "partition id")',
           'need(guid.int != 0, "partition id")', "two partitions with the same GUID"),
    Mutant("W06", "wire", WIRE, 'need(number > 0 and number not in numbers, "partition number")',
           'need(number > 0, "partition number")', "two partitions with the same number"),
    Mutant("W07", "wire", WIRE, "need(all(a.end <= b.start for a, b in pairwise(parts)), \"overlap\")",
           "need(all(a.start <= b.start for a, b in pairwise(parts)), \"overlap\")",
           "overlapping partitions accepted"),
    Mutant("W08", "wire", WIRE,
           'need(usable[0] <= low < high <= usable[1], "partition outside usable area")',
           'need(True, "partition outside usable area")', "a partition outside the GPT usable area"),
    Mutant("W09", "wire", WIRE,
           "known = physical if physical >= logical and physical % logical == 0 else None",
           "known = physical", "an invalid physical sector size used as geometry"),
    Mutant("W10", "wire", WIRE, 'need(raw_length <= size - 36, "descriptor raw length")',
           'need(True, "descriptor raw length")', "a raw length beyond the declared size"),
    Mutant("W11", "wire", WIRE, "if offset == 0 or not 36 <= offset < size:", "if offset == 0:",
           "a label offset inside the header read as text"),
    Mutant("W12", "wire", WIRE, 'need(count > 0, "no extent")', 'need(True, "no extent")',
           "a volume without extent accepted"),
    Mutant("W13", "wire", WIRE, 'need(0 < value <= MAX_I64, "length value")',
           'need(0 <= value <= MAX_I64, "length value")', "a zero-length device accepted"),
    # ---------------------------------------------- fixture attestation (A)
    Mutant("A01", "attest", ATTEST, 'report.get("is_read_only") is read_only',
           'report.get("is_read_only") is not None', "a writable fixture attested"),
    Mutant("A02", "attest", ATTEST, "0 <= number < 0xFFFFFFFF", "0 <= number <= 0xFFFFFFFF",
           "the reserved disk number accepted"),
    Mutant("A03", "attest", ATTEST,
           'check(report.get("attached") is True, "not attached")',
           'check(report.get("attached") is not False, "not attached")',
           "a missing attached flag accepted"),
    Mutant("A04", "attest", ATTEST, 'check(len(backed) == 1, "fixture backing association ambiguous")',
           'check(len(backed) >= 1, "fixture backing association ambiguous")',
           "an ambiguous image association accepted"),
)


def copy_tree(target: Path) -> None:
    files = subprocess.run(["git", "-C", REPO, "ls-files", "-z"], check=True,
                           capture_output=True).stdout.decode().split("\0")
    for name in filter(None, files):
        source = REPO / name
        if source.is_file():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target / name)


def run_suite(copy: Path, suite: str) -> tuple[str, float]:
    env = dict(os.environ, PYTHONPATH=str(copy), PYTHONDONTWRITEBYTECODE="1")
    started = time.monotonic()
    try:
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *SUITES[suite]],
            cwd=copy, env=env, capture_output=True, timeout=TIMEOUT, check=False,
        )
    except subprocess.TimeoutExpired:
        return "TIMEOUT", time.monotonic() - started
    status = {0: "PASSED", 1: "FAILED"}.get(done.returncode, f"ERROR {done.returncode}")
    return status, time.monotonic() - started


def main() -> int:
    parser = argparse.ArgumentParser(description="Targeted mutation campaign on v3.")
    parser.add_argument("--only", help="comma-separated mutant ids")
    args = parser.parse_args()
    chosen = set(args.only.split(",")) if args.only else None
    mutants = [m for m in CATALOGUE if chosen is None or m.id in chosen]
    with tempfile.TemporaryDirectory(prefix="recoverpy-mutation-") as folder:
        copy = Path(folder)
        copy_tree(copy)
        for suite in sorted({m.suite for m in mutants}):
            status, _ = run_suite(copy, suite)
            if status != "PASSED":
                print(f"BASELINE_FAIL {suite}: {status}")
                return 2
        survivors: list[str] = []
        for mutant in mutants:
            path = copy / mutant.path
            original = path.read_text(encoding="utf-8")
            if original.count(mutant.old) != 1:
                print(f"ANCHOR {mutant.id}: found {original.count(mutant.old)} times in {mutant.path}")
                return 2
            path.write_text(original.replace(mutant.old, mutant.new), encoding="utf-8")
            try:
                status, seconds = run_suite(copy, mutant.suite)
            finally:
                path.write_text(original, encoding="utf-8")
            verdict = {"FAILED": "KILLED", "PASSED": "SURVIVED"}.get(status, status)
            if verdict != "KILLED":
                survivors.append(mutant.id)
            print(f"{mutant.id} {verdict:<9} {seconds:5.1f}s  {mutant.mistake}", flush=True)
    print(f"{len(mutants) - len(survivors)}/{len(mutants)} killed; not killed: {survivors or 'none'}")
    return 1 if survivors else 0


if __name__ == "__main__":
    raise SystemExit(main())
