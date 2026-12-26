# RecoverPy 3.0.0a1 — qualification record (R09)

Release gates G0–G7 of the reference (§20.9) for the candidate on branch
`v3`. Status words: **PASS** (proven where stated), **NOT RUN** (no proof;
never inferred from fakes), **FAIL**. Fakes prove contracts, never a native
profile. A gate passes for the scope the README announces; what is outside
that scope is listed and not promised.

Candidate: version `3.0.0a1`, commit `324eddd`. Nothing has been tagged or
published. Every check below runs on each push to `v3`; none is manual.

| CI run | Result |
|---|---|
| `pytest.yml` 48091527826 | lint, mutation, 6 ABI, 6 native raw, 3 performance, 11 test jobs: all PASS (three macOS jobs re-run after GitHub assigned them no runner) |
| `package.yml` 48091527723 | build + 12 smoke jobs PASS (wheel and sdist, outside the checkout, then in a real terminal) |

Artifacts of run 48091527723, matching its `SHA256SUMS` (attestation of
that run only, not a reproducibility claim):

```
1929a77b3935698a0c2e46f18cae56a71c8fbc9e4f1be95f5b23c6153b51c303  recoverpy-3.0.0a1-py3-none-any.whl
b623630e224bba8dc7bc0e64ab10bd6dc40314811902c749d5996228f7703a2a  recoverpy-3.0.0a1.tar.gz
```

## Environments

| Runner | Arch | Python (tests) | Native raw bench | Package smoke |
|---|---|---|---|---|
| ubuntu-24.04 | x86-64 | 3.11, 3.12, 3.13, 3.14 | root, then the runner user | wheel 3.11/3.14, sdist 3.12 |
| ubuntu-24.04-arm | arm64 | 3.13 | root, then the runner user | wheel 3.13 |
| windows-2025 | x86-64 | 3.11, 3.14 | elevated token, then a fresh standard account | wheel 3.11/3.14, sdist 3.12 |
| windows-11-arm | ARM64 | 3.13 | elevated token, then a fresh standard account | wheel 3.13 |
| macos-15 | arm64 | 3.11, 3.14 | root, then the runner user | wheel 3.11/3.14, sdist 3.12 |
| macos-15-intel | x86-64 | 3.13 | root, then the runner user | wheel 3.13 |
| development machine | Linux x86-64 | 3.12, 3.14 | — (no device opened) | — |

The native raw bench (`scripts/qualification/native/bench.py`) only runs on
a disposable runner (`GITHUB_ACTIONS=true`). It creates its fixtures itself,
attaches them read-only (losetup, `hdiutil attach -readonly -nomount`,
`Mount-DiskImage -Access ReadOnly`), attests that the attached disk is backed
by that very file before any open, and detaches it after. No other device of
a runner is ever opened.

## What the native raw bench proves (each of the 6 runners)

1. **64 MiB GPT disk** (two partitions, FAT16 and raw; sha256 `e127094c…`):
   - as the administrator, the whole disk and the raw partition are read
     in full and compared byte for byte, including unaligned reads, the
     a read clipped at the end and a refused read past it; health stays
     valid;
   - search of the three markers of the raw partition (one across a block
     boundary): 3 hits at the expected offsets; preview bytes exact; a
     save next to the fixture, whose destination proof is UNKNOWN, creates
     nothing without consent, then writes the expected bytes after it;
   - as an ordinary account (`environment_advice().elevated` is false):
     opening the disk is refused with "access denied", and the image route
     works on the same machine;
   - the fixture files are unchanged after detaching (SHA-256).
2. **Disk of more than 8 GiB** (a sparse image on Linux and macOS, a
   dynamic VHD on Windows, under 1 MiB on disk):
   - markers just below and above 2**31, 2**32, 8 GiB and at the end;
     reads across each, 300 random samples and the last sector compared to
     the marker list; a read past the end is refused;
   - 4096-byte logical sectors on Linux (512 elsewhere), checked against
     the geometry the backend reports;
   - full search of the disk finds the marker above 2**32; saved after
     consent; the backing file is unchanged.
3. **Deleted and replaced files on a real filesystem** (§27.6): a fresh
   64 MiB disk is formatted ext4 (Linux), NTFS (Windows, `Format-Volume`
   on the VHD) or APFS (macOS, `diskutil eraseDisk`) and mounted on a
   private folder; `live.txt` is written, `deleted.txt` written then
   deleted, `replaced.txt` atomically replaced; markers are unique per
   run. After a clean unmount the disk is reattached read-only and each
   marker is searched with the product: the hits must equal an
   independent oracle of the disk bytes (first match per display block),
   and the live marker must be found. Whether the deleted and old
   contents are still on disk is recorded as an observation only (on
   every run so far, ext4, NTFS and APFS: still present, and found).
4. **Stale descriptor** (§30.7 RAW-CHANGE): a disk is listed, detached,
   another one attached; opening the old descriptor is refused ("device
   changed" on Linux and macOS, "not found" on Windows), never
   redirected to the new disk.
5. **Unreadable range, Linux only** (§24.7): a read-only device-mapper
   device built from `zero` and `error` targets (no backing disk, unique
   name and UUID, checked in sysfs before use): reads before and after
   the bad range are exact, every read touching it fails, and a search
   ends FAILED with its frontier before the bad range, never COMPLETED.
6. **Mapped volumes, Linux only** (§15.3): real LVM and LUKS volumes on two
   fresh loop devices. Both are complete mappings backed by the first disk
   only; once the volume has a snapshot stored on the second disk it is
   incomplete, and a write to it is seen reaching that second disk.
7. **Btrfs, Linux only** (§15.3): one filesystem on two fresh loop devices,
   destination in a subvolume. Both members are found, and each of them as
   the source makes the destination refused.
8. **Virtual disk host, Windows only** (§19.5, not run yet): the volume found
   for the attached fixture VHD is the one holding its file.

The ABI job compiles `abi_check.c` against the real SDK headers on each
runner, for the native architecture and the other one (macOS arm64 and
x86_64; Windows x64 and ARM64), and checks the product's ctypes layouts and
constants (`product_abi.py`) on the native one.

## Performance (§11.5, §31.6; diagnostic, never a gate on time)

`scripts/qualification/perf_bench.py` on three 256 MiB text images (no
hit, 16 hits, one hit every 64 KiB), each measurement in its own process,
median of 3 runs, warm page cache (nothing is purged; these are not
cold-cache or universal throughputs). v2 is the base `639d706`, run on
the same file (Linux only). The job fails only on a wrong state or hit
count.

| Runner | Set | v3 wall (s) | v2 wall (s) | v3 / v2 peak RSS (MiB) | v3 / v2 read syscalls | v3 preview (ms) |
|---|---|---|---|---|---|---|
| ubuntu-24.04 (CI) | no hit | 0.09 | 0.14 | 29 / 70 | 258 / 36 | — |
| ubuntu-24.04 (CI) | rare | 0.09 | 0.13 | 29 / 70 | 258 / 52 | 0.3 |
| ubuntu-24.04 (CI) | frequent | 0.11 | 0.29 | 32 / 74 | 258 / 4132 | 0.3 |
| windows-2025 (CI) | no hit / rare / frequent | 0.17 / 0.17 / 0.20 | — | 26 / 26 / 29 | — | 0.7 |
| macos-15 (CI) | no hit / rare / frequent | 0.13 / 0.12 / 0.36 | — | 30 / 30 / 32 | — | 1.2 |
| development machine | no hit / rare / frequent | 0.28 / 0.28 / 0.33 | 0.39 / 0.41 / 0.94 | 25–28 / 70–79 | 258 / 36–4132 | 0.4–0.5 |

Reading: v3 is faster than v2 on every set, and its peak RSS does not grow
with the source (25 MiB at 32 MiB and at 256 MiB). v3 issues more,
smaller reads (1 MiB chunks, see the LEDGER deviations); v2 re-read the
disk for every hit (4132 reads with 4096 hits), v3 never does. The v2
preview figure was a bare `pread` (0.1 ms), not comparable with v3's
worker round trip, so it is left out.

## Mutation testing (§28)

`mutmut` (pinned in the `mutation` dependency group, configured in
`pyproject.toml`) mutates the pure core: scanner, query, geometry, reader,
health, selection, export policy and service, output-file helpers,
Windows reply parsers. It runs the unit and contract tests against each
mutant. Error messages are not mutated. Weekly and on demand
(`mutation.yml`); the survivors are listed in the job summary
(`mutation_report.py`). It is an audit tool, not a gate: no target score.

Development machine, 1773 mutants, about 8 minutes:

| | killed | survived | timeout | no test reaches it |
|---|---|---|---|---|
| first run | 1352 | 392 | 10 | 19 |
| after the new tests | 1400 | 344 | 10 | 19 |

The new tests cover the real holes the first run showed: a read spanning
several native transfers, the exact block and byte limits and the version
of the selection, short and chunked writes, Windows collision codes, a
non-regular output, the edges of the GPT usable area and partition
entries, the scanner's input checks. Most remaining survivors change only
diagnostics (an error's offset or length) or are equivalent (a wider read
window); they are read when the core changes, not chased to zero.

## Gates

| Gate | Status | Proof | Outside the announced scope |
|---|---|---|---|
| G0 baseline | PASS | 57 v2 objectives traced in `TEST_MIGRATION.md` (successor or justified inversion); 15 V8 anomalies closed by inverse tests (LEDGER, anomaly table) | — |
| G1 core safe | PASS | reader/session/identity, exclusive no-follow output, no false success, cancellation and bounded queues, exact export bytes: `tests/unit`, `tests/contract` on 6 runners | — |
| G2 real image mode | PASS | UI Pilot workflow on a real image file (open, search, inspect, add, save, SHA-256 of source unchanged) on 6 runners; artifact smoke of the built wheel and sdist outside the checkout; image route as a non-administrator on every OS, Windows standard account included (native raw bench) | — |
| G3 raw Linux | PASS | attested loop device, x86-64 and arm64: whole disk and partition exact, EOF, alignment, 4096-byte sectors, offsets beyond 2**32; ext4 with deleted and replaced files searched against the oracle; stale descriptor refused; device-mapper error range ends the search FAILED; searched again skipping unreadable ranges, a 4 KiB bad range is reported exactly (COMPLETED_WITH_GAPS, every readable block found) and a 64 KiB one stops at the isolation bound (READ_ERROR_LIMIT); ordinary user refused; destination proof UNKNOWN → consent; sysfs/mountinfo/ioctl contracts; read-only discovery and SHARED/UNKNOWN proofs on the development machine (R06) | physical disks (USB, NVMe, SD), dm-crypt, LVM, RAID: not run, not announced |
| G4 raw Windows | PASS | attested VHD, x64 and ARM64: disk and partition exact, EOF, alignment; dynamic VHD of more than 8 GiB (high DWORD); NTFS with deleted and replaced files searched against the oracle; stale descriptor refused; SDK ABI for x64 and ARM64; standard token refused while its image route works; destination proof; real enumeration of disks/volumes (R07) | physical disks, BitLocker, Storage Spaces, 4Kn media: not run, not announced |
| G5 raw macOS | PASS | attested raw disk image (`hdiutil`, CRawDiskImage), arm64 and x86-64: disk and slice exact, EOF, alignment, offsets beyond 2**32; a fresh APFS filesystem with deleted and replaced files searched against the oracle; stale descriptor refused; SDK ABI for arm64 and x86_64; ordinary user refused; real IOMedia inventory, provider walk, SHARED proof (R08) | internal disks, FileVault, a TCC refusal: not run, not announced |
| G6 UX & privacy | PASS | every displayed name, path, query and preview sanitized (controls, NUL and invalid UTF-8 visible, never interpreted); the interface checklist of the reference in `tests/ui/test_screens.py` (paste and `?`, start guards, Tab/Shift+Tab, 40×12 and 80×24 with resize, literal device names, NUL-only block saved exactly, offsets, remove and discard, retry after a failed save, any destination folder reachable, quit during a 4 GiB scan); redacted fatal errors and exit codes, `--debug` log on stderr only, no disk log: Pilot and unit tests on 6 runners; the installed `recoverpy` in a real terminal (pty on Linux and macOS, ConPTY on Windows) on 12 smoke jobs: keyboard help, a non-ASCII query, search, resizes, quit with exit code 0, terminal modes restored | — |
| G7 release | PASS up to publication | `package.yml`: wheel/sdist built once, manifest and METADATA version checked, SHA-256 recorded, the same files installed and smoked on 6 runners; README support table matches this record | tag, release workflow review, publication: maintainer decision, not done |

## Local evidence (development machine, commit of this record)

- `uv run pytest -q`: 587 passed, 11 skipped (native Windows/macOS tests).
- Branch coverage `--cov=recoverpy --cov-branch`: 85 % total. Native
  bindings are covered on their runner only; fakes are not counted as
  native proof.
- `check_test_isolation.py`: every collected test passes run alone.
- `architecture_guard_v3.py .`: 78 modules, 213 edges, 0 issues.
- `mutmut run`: 1400 of 1773 mutants killed (above). `perf_bench.py --mib 256 --repeat 3`: table above.
- `ruff check`: clean. `pyright` strict, for Linux, Darwin and Windows:
  0 errors (also run in CI, job `lint`).

## Decision

- **3.0.0a1 alpha: ready for the maintainer's review.** G0–G6 pass for the
  announced scope; G7 stops at publication, which is the maintainer's call.
- **3.0.0 stable: on the qualified scope only.** Every native proof uses a
  disk the OS attaches from a file (loop, VHD, hdiutil); physical hardware
  stays "not qualified" in the README. No step on a Mac or a Windows
  machine is expected from the maintainer: proofs for those two OS come
  from CI only. Physical media can move to "qualified" through reports of
  alpha testers, or on Linux through an optional read of a USB stick or SD
  card by the maintainer (read-only, through the TUI).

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
4. Then `3.0.0rc1`, and `3.0.0` with the same support table, unless a
   report of the alpha changes it.
