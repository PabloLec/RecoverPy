# RecoverPy v3 — work ledger

Tracking document required by the v3 design reference ("socle", v0.20, §32.5).
It records, per lot, what was done, what was verified and what remains. It is
not a second specification: behaviour contracts live in the reference document.

States: `TODO` / `DOING` / `BLOCKED` / `DONE_LOCAL` (verified on the Linux dev
machine and ordinary CI) / `QUALIFIED` (native proof collected).
Gap classes: `BLOCKING_CODE`, `BLOCKING_RELEASE`, `DEFERRED`, `DONE`.

## Branch policy

- All v3 work happens on the `v3` branch. `main` keeps the 2.3.x line intact.
- No release, tag or package publication from this branch until R09 gates pass
  and the maintainer approves.
- One coherent change per commit; moves are separated from behaviour changes.

## R00 — Baseline and CI preparation — DONE_LOCAL

- Reference commit of the design document: `639d706b` (v2.3.0, `main`).
- `v3` created from `639d706b`, then PR #652 (TUI modernization) merged into
  it: `85eeea5`. The reference document predates #652; it touches UI files only
  (screens, CSS, widgets, `models/search_result.py`, new `ui/theme.py`,
  `ui/motion.py`, `ui/widgets/banner.py`, `ui/widgets/search_status_pulse.py`).
  No storage/search/saver behaviour changed, so the V8 audit findings still
  apply as written.
- Environment: Linux x86_64, CPython 3.14.5, uv 0.11.18, Textual 8.2.8.
- `uv sync --locked --no-build` fails locally with uv 0.11.18 (editable project
  has no wheel); `uv sync --locked` works. CI keeps `--no-build`, which passes
  there.
- `pytest --collect-only -q`: 57 tests. `pytest -q`: 57 passed in 30.6 s
  (7.5 s at `639d706b`; the extra time comes from the #652 UI animations
  exercised by the workflow tests).
- CI (`pytest.yml`): matrix Ubuntu 24.04 × 3.11–3.14 (required), Windows 2025
  and macOS 15 × 3.11/3.14 (diagnostic until R05, expected to fail on v2
  Linux-only imports). Removed the unused `apt-get install progress`. Added a
  `native_device` marker, excluded from ordinary runs. Runs on pushes to `v3`.
- Oracle kit: the 61 reference prototypes were extracted (SHA-256 verified)
  outside the repository. They are used as independent oracles, never copied
  into `recoverpy/`.
- Native qualification lane Q: NOT RUN (no attested fixture workflow yet).

## R01 — Suite independence and characterisation — DONE_LOCAL

- All fixtures function-scoped, no `session_mocker`; per-test state only
  (details and the 57-objective map in `TEST_MIGRATION.md`).
- `scripts/qualification/check_test_isolation.py`: 57/57 pass in isolation,
  reversed and shuffled (seed 20261207).
- The v2 tests still characterise v2 behaviour; bug inversions happen in the
  lot that fixes each bug, not here.

## Known anomalies to close (reference §20.3, §2.1, §24)

| ID | Lot | Status |
|---|---|---|
| V8-A14 order-dependent tests / vacuous assertion | R01 | DONE |
| V8-A12 implicit debug FileHandler in temp dir | R02 | TODO |
| import chain pulls `fcntl` / `geteuid` (Windows import failure) | R02 | TODO |
| V8-A3/A4/A5 metadata not from the same handle, dir/FIFO accepted | R03 | TODO |
| V8-A8/A9/A10, V12-A1/A2 stop, validation, converter hang, progress | R04 | TODO |
| V8-A1/A2/A6/A7/A11/A13/A15 save, symlink, IDs, markup, paste, fatal | R05 | TODO |
