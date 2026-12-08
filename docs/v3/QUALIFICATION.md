# RecoverPy 3.0.0a1 — qualification record (R09)

Release gates G0–G7 of the reference (§20.9) for the candidate on branch
`v3`. Status words: **PASS** (proven where stated), **PARTIAL** (part of the
gate proven, the rest NOT RUN), **NOT RUN** (no proof; never inferred from
fakes), **FAIL**. Fakes prove contracts, never a native profile.

Candidate: version `3.0.0a1`, commit `a02c266`. Nothing has been tagged
or published.

| CI run | Result |
|---|---|
| `pytest.yml` 48038870295 | 8/8 jobs PASS (Ubuntu 3.11–3.14, Windows 3.11/3.14, macOS 3.11/3.14) |
| `package.yml` 48038870353 | build + 9/9 smoke PASS (wheel 3.11/3.14 and sdist 3.12 on each OS) |

Artifacts of run 48038870353 (attestation of that run only, not a
reproducibility claim):

```
c242d4831c19ece47a77f3f02c0504ebdc0578f97319b1adc3a596ea36741d83  recoverpy-3.0.0a1-py3-none-any.whl
cbbe947092667c7a154186814380a74a7c71e69fa1bc7e0301a11d2a6cd2f3bf  recoverpy-3.0.0a1.tar.gz
```

## Environments

| Where | OS / arch | Python | Privileges |
|---|---|---|---|
| Development machine | Linux x86-64 | 3.12, 3.14 | user (no device opened) |
| CI `pytest.yml` | ubuntu-24.04 x86-64 | 3.11–3.14 | runner user, not root |
| CI `pytest.yml` | windows-2025 x86-64 | 3.11, 3.14 | elevated administrator token |
| CI `pytest.yml` | macos-15 arm64 | 3.11, 3.14 | admin user, not root |
| CI `package.yml` | the three above | 3.11, 3.12 (sdist), 3.14 | same |

No CI job opens a device node or reads a sector of a runner disk.

## Gates

| Gate | Status | Proof | Missing |
|---|---|---|---|
| G0 baseline | PASS | 57 v2 objectives traced in `TEST_MIGRATION.md` (successor or justified inversion); 15 V8 anomalies closed by inverse tests (LEDGER, anomaly table) | — |
| G1 core safe | PASS | reader/session/identity, exclusive no-follow output, no false success, cancellation and bounded queues, exact export bytes: `tests/unit`, `tests/contract` on 3 OS × 2+ Pythons | — |
| G2 real image mode | PASS (Linux, macOS standard user; Windows elevated only) | UI Pilot workflow on a real image file (open, search, inspect, add, save, SHA-256 of source unchanged) on 3 OS; artifact smoke of the built wheel and sdist outside the checkout on 3 OS | Windows standard (non-elevated) user: NOT RUN |
| G3 raw Linux | PARTIAL | sysfs/mountinfo/ioctl contracts on synthetic trees; development machine read-only discovery and SHARED/UNKNOWN proofs (R06) | loop-device fixture read (exact bytes, EOF, alignment): NOT RUN |
| G4 raw Windows | PARTIAL | real enumeration of disks/volumes, real final path/extents and destination proof, regular-file seek/read on windows-2025 (R07) | attested VHD read, SDK ABI check (`abi_check.c`), standard token, ARM64: NOT RUN |
| G5 raw macOS | PARTIAL | real IOMedia inventory, provider walk, getfsstat/fstatfs layout, SHARED proof on macos-15 arm64 (R08) | attested DMG read, SDK ABI check, Intel, TCC refusal observed, APFS/FileVault profiles: NOT RUN |
| G6 UX & privacy | PARTIAL | literal labels and markup, multi-line paste, focus/keys, stale saves, bounded results, redacted fatal errors and exit codes, no disk log: Pilot and unit tests on 3 OS | real-terminal smoke (`terminal_manual`): NOT RUN |
| G7 release | PARTIAL | `package.yml` 48038870353: wheel/sdist built once, manifest and METADATA version checked, SHA-256 recorded, same files installed and smoked on 3 OS; README support table matches this record | tag, release workflow review, publication: NOT DONE (maintainer decision) |

## Local evidence (development machine, commit of this record)

- `uv run pytest -q`: 374 passed, 11 skipped (native Windows/macOS tests).
- Branch coverage `--cov=recoverpy --cov-branch`: 83 % total. Native
  bindings are covered only on their runner (`iokit.py` 15 %, `win32.py`
  23 % here); fakes are not counted as native proof.
- `check_test_isolation.py`: each of the 385 collected tests passes run
  alone (order independence, V8-A14).
- `architecture_guard_v3.py .`: 0 issues. `pyright`: 0 errors.
- Artifact smoke, wheel (Python 3.12) and sdist (Python 3.11) installed in
  fresh environments outside the checkout: PASS.

## Decision

- **3.0.0 stable: NO GO.** G3–G5 lack native raw reads on attested
  fixtures and G6 lacks a real-terminal smoke.
- **3.0.0a1 alpha: ready for the maintainer's review.** Every limit above is
  stated in the README (alpha banner, support table, limitations). Images
  are the qualified route; device reads are offered as experimental.

## Release plan (to be run by the maintainer only)

1. Review `pypi-release.yml`: today it builds inside the publishing job.
   §20.8 recommends publishing the exact files proven by `package.yml`
   (same run, SHA-256 checked, isolated job with an environment approval,
   ideally PyPI Trusted Publishing). Not changed here: it touches secrets.
2. `pypi-release.yml` runs on a GitHub release of type `released` (or by
   hand) and then calls the AUR job, which packages whatever `recoverpy`
   PyPI resolves. A GitHub *pre-release* triggers neither; publishing the
   alpha to PyPI by hand must not be followed by the AUR job.
3. Tag `v3.0.0a1` on the reviewed commit, publish it as a pre-release.
4. Before a stable 3.0.0: run the manual native fixtures (G3 loop device,
   G4 VHD, G5 DMG), the SDK ABI checks and a real-terminal smoke on each OS.
