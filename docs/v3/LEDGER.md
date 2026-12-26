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
- No v2 compatibility (maintainer decision during R05): v2 code and tests are
  replaced directly, never kept in parallel or behind skip markers.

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

## R02 — Structural refactoring (bootstrap, boundaries, pure extraction) — DONE_LOCAL

- `recoverpy/__init__.py` side-effect free; `cli.py` parses first, then
  `bootstrap.py` (sole composition root) runs the terminal preflight, builds
  environment advice through lazily imported platform modules and starts the
  app; exit code propagated (console script `recoverpy.cli:main`).
- Logger `recoverpy`, NullHandler by default, bounded in-memory ring for
  `--debug`, no file; logs carry no query, path or exception message (V8-A12).
- Redacted fatal boundary in `RecoverpyApp._handle_exception` (pinned
  Textual 8.2.8 private hook, covered by `tests/unit/test_fatal_error.py`).
- Moves: `lib/storage/block_device_{inventory,metadata}.py` →
  `lib/platforms/linux/{inventory,device}.py` (behaviour unchanged, `fcntl`
  imported on use). `text_processing` no longer touches devices;
  `SearchParams` takes the block size explicitly (one metadata query per
  search instead of two); `SearchResult` is a pure dataclass, Textual rows
  are built by the widget.
- Architecture guard copied unchanged to `scripts/qualification/` (SHA
  `faa4afa5…`); selftest 44/44 in normal and `-O` mode. The v2 findings were
  tracked as transition debt until R05, which removed them: the guard is
  strict since R05 (`tests/architecture/test_architecture_guard.py`).
- Tests: 84 passed; reversed/shuffled order pass. Fresh-interpreter import
  tests block fcntl/termios/ctypes/msvcrt/winreg/textual/rich.
- CI (`0b26573`): Ubuntu 3.11–3.14 pass; macOS 15 3.11/3.14 pass (diagnostic);
  Windows 2025 fails (diagnostic, legacy v2 route).

## R03 — Reader, session, health and regular image — DONE_LOCAL

- `lib/storage`: `errors` (typed, redacted, errno/Win32 domains kept apart),
  `geometry` (signed 64-bit views, aligned ≤8 MiB transfer plan, ≤64 MiB per
  logical read, exact-integer progress), `models` (SourceDescriptor,
  DiscoveryReport, OpenedInfo, Observation), `contracts` (NativeTransport,
  StorageBackend, Reader protocols), `reader` (short-read rules, raw strict),
  `health` (frozen baseline, sticky epoch, 2 s / 64 MiB cadence), `session`
  (single owner, lease, non-blocking close request, close exactly once after
  in-flight reads, no I/O after invalidation; native observations never run
  under the state lock), `service` (injected backends, open handoff closes
  the transport on failure).
- `lib/platforms/regular.py` (type precheck before open, `O_NONBLOCK`,
  `O_BINARY`, same-handle revalidation, pread or locked lseek+read) and
  `lib/platforms/image.py` (no raw namespace, block size 512, alignment 1).
- Version evidence of an image = size + mtime of the handle (ctime is not
  compared: a rename updates it without touching the content).
- Tests: `tests/unit/storage` (random byte oracle on 2 000 views, >4 GiB
  offsets, float progress trap, read/close races, blocked observation) and
  `tests/contract/test_image_source.py` (real files, both read paths, FIFO,
  directory, symlinks, replaced path, append and same-size rewrite detection,
  sparse 5 GiB image, failed handoff). Windows/macOS regular-file runs: CI
  (ordinary runners), native qualification NOT RUN.
- Wired into the UI in R05.

## R04 — Engine and headless orchestration — DONE_LOCAL

- `lib/search`: `query` (historical strip + splitlines semantics, UTF-8
  strict anchor, 64 KiB / 256 lines limits, typed redacted `QueryError`),
  `models` (Hit with exact preview offset, ScanSettings, RetentionBudget,
  ScanState, RunSnapshot, pages), `scanner` (grouped exact scan: first hit
  per display block, multi-line proximity on bytes in [gW, (g+2)W),
  window frontier committed only after every pending hit was admitted),
  `result_pipe` (items AND bytes budget over every reservation, atomic
  admission under one Condition, PAUSED_LIMIT, confirmed lot release with
  an epoch token, single stop/end linearization), `engine` (one non-daemon
  producer per run, manual pause distinct from the limit, non-blocking stop,
  forced health checks at start and end, admission guarded by the session
  health, COMPLETED only on full coverage), `capture` (historical vs current
  bytes on absolute intersections).
- `lib/storage/session`: scan/preview leases alternate when both wait.
- `lib/export`: `models` + `selection` (16 MiB / 32768 blocks, no mixing of
  sources, explicit replace, refused Add purges nothing). No output yet.
- `lib/application`: `workers` (OpenHandoff with a single closer, LatestWorker
  coalescing previews), `controller` (non-blocking API, poll() snapshots,
  close via one closer thread after the run and preview workers returned).
- Search depends on `storage.contracts.SourceSession`, not on the session
  class. The v3 engine lives in `scanner.py`/`engine.py`; the v2 modules were
  deleted at the R05 cutover.
- Tests: byte oracles (4 000 scanner cases, 5 000 capture cases), the 120
  randomized result-pipe scenarios plus limit/queue cancellation and a 20 000
  hit stress, ScanRun on real files (oracle, pause without lease, limit,
  release, stop, read fault, unexpected exception, source change), workers,
  and the headless controller route on a real image (open → search →
  pause/resume → preview → Add → second search on the same handle → close,
  open failure, close while opening, close during a limited scan, blocked
  native read during close, invalidation). 237 tests, isolation checks pass.

## R05 — Image vertical slice, safe export and TUI cutover — DONE_LOCAL

- `lib/export`: `policy` (historical TEXT rendering, exact contiguous BINARY,
  collision-free `recoverpy-<timestamp>-<token>` names, destination verdict:
  image sources allowed, raw sources need a confirmation), `contracts`
  (portable basename, `Destination`, `WriteReport`), `service` (bounded name
  retries, outcomes NOT_CREATED / PARTIAL / COMPLETE_UNCONFIRMED / SAVED; a
  failed output is never unlinked).
- Destinations: `platforms/posix.PosixDestination` (parent pinned with an
  O_DIRECTORY fd, exclusive create through `dir_fd`, O_NOFOLLOW, mode 0600,
  fsync, single close, path confirmed after close) and
  `platforms/windows/destination.WindowsDestination` (path-based exclusive
  create with parent identity checks, device namespaces refused). Shared
  helpers in `platforms/regular`.
- Controller: coalesced off-thread discovery, `open_source(descriptor)`
  (`open_image` describes then opens), one non-daemon save job, selection
  reset only after SAVED with an unchanged version, `query_problem`, `idle`
  and `wait_idle` cover every owned worker.
- TUI rewired on the controller (same look as PR #652): one App timer polls
  snapshots and hands them to every screen; multi-line query (TextArea);
  devices from discovery plus a disk image path or file picker; paged results
  (200 rows per page, never one widget per retained hit), pause distinct from
  the limit, confirmed lot release; block viewer with coalesced previews,
  capture/current comparison and explicit replace; save screen with no
  default folder, Text/Binary (binary only for contiguous selections),
  explicit outcomes and the raw-source confirmation; quit asks when the
  selection is unsaved and exits only once every worker returned; environment
  advice is a notice, never a blocking modal; recovered bytes are rendered
  without markup and without control/bidi characters; F1 opens the help
  (`?` stays typable in the query). Footer bindings refresh on state changes
  only (they rebuilt the footer on every snapshot).
- Bootstrap wires storage (image backend), export and the controller; the CLI
  gains `--source IMAGE`; the supervisor shuts the controller down and waits
  for it after `app.run()`.
- Removed (no v2 left): `lib/saver.py`, `lib/search/binary_scanner.py`,
  `lib/search/search_engine.py`, `lib/storage/byte_range_reader.py`,
  `models/`, `platforms/linux/inventory.py` and `device.py`, the partition
  list and folder-only tree widgets, every v2 test, fixture and skip marker.
  Linux raw devices return with the v3 backend in R06; until then the
  advice honestly reports disk images only.
- Architecture guard: 0 findings, strict; `ARCHITECTURE_DEBT.md` removed.
- Tests: controller save/discovery tests and `tests/ui/test_workflow.py`
  (real temporary image, no mock: full workflow with the source hash
  unchanged, double save → one file, empty selection, control sequences
  never rendered, unreadable image, back then new search, quit confirmation
  and worker shutdown, non-blocking advice, help). `scripts/ui_preview.py`
  renders the screens from a synthetic image.

## R06 — Linux raw backend and storage topology proof — DONE_LOCAL

- `lib/storage/topology`: pure bounded closure over backing relations
  (depth 64, 4096 nodes, 16384 edges, cycle vs diamond, longest path on the
  DAG), SHARED / DISJOINT / UNKNOWN, semantic digest binding a consent to the
  evidence and the request. Checked against an independent fixed-point
  oracle on 6 000 random graphs.
- `platforms/linux/mountinfo`: bounded mountinfo/fdinfo parsers (split on
  ` - `, one-pass octal unescape, pseudo roots such as nsfs accepted) and
  `ProcMounts.observe_directory` (mount ID of a pinned fd joined to
  mountinfo, device and namespace cross-checked, two agreeing observations).
- `platforms/linux/sysfs`: verified block nodes (subsystem + dev index),
  partition parent and `slaves` as backing (never `holders`, never a name
  suffix), incarnation from `diskseq`, conservative terminal policy (whole
  disk outside `devices/virtual` with `diskseq` and an empty `slaves`);
  inventory with sizes in 512-byte sysfs units and `mapper/<name>` labels.
- `platforms/linux/device`: `LinuxBlockBackend` — discovery from sysfs and
  mountinfo only (no device opened, no command), loops/RAM disks/zram and
  empty devices hidden by default (`include_all` exists, no UI toggle yet);
  open read-only, S_ISBLK and major:minor checked before and on the handle,
  incarnation compared, size/logical/physical sector sizes from the handle
  through native-endian ioctls (64-bit ABI only, refused otherwise),
  optional capabilities (BLKPBSZGET, BLKGETDISKSEQ) never fail an open; no
  root check. Health observation compares device, incarnation and size.
- `platforms/linux/proof`: `LinuxStorageProof` — destination mount from the
  pinned directory fd, filesystem node backed by the verified data device
  (FAT family complete; ext*/XFS/Btrfs/overlay/network/tmpfs incomplete),
  mount source device used only as a positive (shared) hint.
- Export: destinations call a guard with the pinned parent descriptor just
  before the exclusive create and again before the first byte;
  `application/consent.ExportAttempt` takes a fresh proof each time: SHARED
  stops for good, DISJOINT proceeds, UNKNOWN needs a consent for that exact
  digest, a changed digest retires the consent for the attempt. The UI asks
  only after an attempt stopped with nothing created. Image sources need no
  proof (a new file cannot modify the image). `destination_verdict` and the
  blanket raw-source confirmation were removed.
- Bootstrap registers the Linux backend and proof on Linux only; the advice
  reports raw devices as supported there again.
- Verified on the development machine (read-only sysfs/procfs, no device
  opened): discovery lists the NVMe disk, its partitions and the dm-crypt/LVM
  volumes with mounts; with a partition of that disk as source, `/boot` and
  `/tmp` (ext4 on LVM on dm-crypt on the same disk) are SHARED and
  `/dev/shm` is UNKNOWN.
- Tests: synthetic sysfs/procfs trees and an image posing as a block device
  through injected stat/fstat/ioctl (reads still use `pread`), proof and
  consent stages, destination guard contracts, raw-source controller saves,
  UI consent flow. Windows destinations pass no pinned handle yet: raw
  saves there would always need a consent (R07).
- NOT RUN: native raw fixture (loop device, G3), Btrfs device enumeration and
  loop backing resolution (P1, they stay UNKNOWN), DM fault injection.

## R07 — Windows raw backend and destination proof — DONE_LOCAL

- `platforms/windows/wire`: pure decoders of native replies (drive layout
  EX, disk extents, device/alignment descriptors, device number, geometry
  EX, length, FILE_ID_INFO, MULTI_SZ, final paths, volume GUID names).
  Nothing read past the reported count, no partial record, overlapping or
  out-of-disk partitions reject the layout, physical sector never inferred.
  Buffer growth only on ERROR_MORE_DATA / ERROR_INSUFFICIENT_BUFFER, capped.
- `platforms/windows/api`: narrow `Api` protocol, closed list of control
  codes, `NativeError` (winerror read right after the failing call) and
  `ConfigError` (CONFIGRET, never mixed with GetLastError).
- `platforms/windows/win32`: ctypes bindings resolved only on Windows,
  fixed-width types (no c_long), argtypes/restype everywhere, LARGE_INTEGER
  as c_int64, `SetThreadErrorMode` around calls that may hit empty drives.
- `platforms/windows/inventory`: disks from GUID_DEVINTERFACE_DISK (no
  PhysicalDrive probing), volumes from FindFirst/NextVolumeW closed with
  FindVolumeClose, mount points, extents, bus descriptor (serial number never
  read), all on query-only handles. Partial stages are reported, not hidden.
- `platforms/windows/device`: `WindowsRawBackend` — disks, volumes, and
  partitions not covered by a volume (the table needs a read-only open; a
  standard user simply does not see them). Open: GENERIC_READ, share
  read/write, OPEN_EXISTING, no flag, no lock/dismount; disk number, volume
  extents or partition range re-read on the handle; size and sector sizes
  from the handle; FSCTL_ALLOW_EXTENDED_DASD_IO on volumes (best effort).
  Reads: seek then read under one lock into a sector-aligned buffer, exact
  count only (short read = error, nothing published).
- `platforms/windows/proof`: destination volume from the pinned handle's
  final path in the GUID namespace, disks from its extents, disks with a
  direct bus (SATA, NVMe, USB...) as endpoints; virtual, file-backed,
  Storage Spaces, RAID, iSCSI or unverified disks stay incomplete; network
  shares are UNKNOWN. Digest bound to the source identity and the volume,
  not to the directory, so the directory and file proofs agree.
- `platforms/windows/destination`: the directory is pinned by a handle for
  the attempt; the guard gets it before the exclusive create, then the
  handle of the created file itself before the first byte.
- `platforms/windows/environment`: token elevation as a UX hint only.
- Bootstrap wires the backend, proof and pinned destination on Windows;
  raw consent tests now also run on Windows.
- Tests: byte fixtures built independently of the decoders, every prefix
  truncation, 15 000 random corruptions, 5 000 generated MULTI_SZ; a
  scripted Win32 surface for discovery/open/read/identity/close; native
  runner tests: real enumeration (no sector read), real seek/read on an
  ordinary file, real final path/extents and destination proofs.
- CI run 47903030763 (763ce4b): native tests PASS on windows-2025 with
  Python 3.11 and 3.14 (real enumeration, regular-file seek/read, final
  path/extents proof, pinned destination, token elevation), raw consent
  controller and UI tests PASS on Windows. Windows and macOS jobs are now
  blocking (they were diagnostic while v2 code remained).
- NOT RUN: abi_check.c with the Windows SDK (needs an MSVC job), raw reads of
  an attested VHD (G4, manual), ARM64, BitLocker plaintext behaviour,
  virtual disk dependency resolution (P1). Disk numbers can be reused after
  a hot-plug: the source handle re-checks its own identity, the proof
  re-reads numbers on query-only handles but cannot tell a reused number.

## R08 — macOS raw backend and destination proof — DONE_LOCAL

- `platforms/darwin/wire`: pure decoders. CFString extents decoded from the
  exact byte count CFStringGetBytes reports (never `.value`), BSD names
  strict ASCII of the exact UTF-16 length matching `disk[0-9]+(s[0-9]+)*`;
  `collect` owns the IOKit iterator and every object, restarts (3 attempts,
  cap 4096) when IOIteratorIsValid is false, never merges generations;
  DKIOC codes encoded from Darwin `_IOR`; 64-bit inode `struct statfs`
  (2168 bytes, offsets of §14.7).
- `platforms/darwin/api`: narrow `Native` protocol (media, lookup by BSD
  name, provider ancestry, getfsstat, fstatfs), read-only by construction.
- `platforms/darwin/iokit`: ctypes over IOKit/CoreFoundation/libSystem,
  loaded only on macOS. io_object_t 32-bit, kern_return_t int32, CFIndex
  signed long, CF Boolean 8-bit, boolean_t 32-bit; Create/Copy/Next results
  released once in `finally`, matching dictionaries consumed; `$INODE64`
  symbols for x86_64 processes (Rosetta included). No Disk Arbitration
  session, no run loop, no user client, no `diskutil`.
- `platforms/darwin/device`: `DarwinRawBackend` over `/dev/rdiskN`. Kinds
  from the IOService provider chain (whole medium with nothing virtual and
  no medium under it = physical disk; APFS, disk images, RAID, CoreStorage
  = logical volume; incomplete walk = unknown device), never from names.
  Open: lstat then O_RDONLY|O_NOFOLLOW, character node with the discovered
  st_rdev on the handle, IOMedia under that BSD name still the same
  registry entry, DKIOC block size/count from the handle (512 never
  assumed) equal to the IOMedia size. Identity = (registry id, st_rdev).
- `platforms/darwin/proof`: destination medium from `fstatfs` on the pinned
  parent descriptor (never a path), both media walked up the IOService plane
  in one observation; only rooted whole media without virtual providers are
  endpoints; APFS, disk images and incomplete walks stay incomplete; only
  FAT-family filesystems are complete. A common medium proves SHARED.
- Destination: `PosixDestination` (pinned parent fd) unchanged.
- UI: a refused open on macOS adds a non-blocking hint that privacy
  settings (Full Disk Access) may also be the cause — never a certainty,
  never a fix for encryption; nothing touches TCC or SIP.
- Bootstrap: darwin advice now reports raw devices; backend and proof are
  wired when the native surface loads, images otherwise.
- Tests: CF extent and identifier cases, 600 randomized iterator
  retry/ownership scenarios, ABI layouts, a fake registry (NVMe + APFS
  container, FAT stick, exFAT disk, disk image) for discovery/open/refusals
  and SHARED/DISJOINT/UNKNOWN; native runner tests read no sector and open
  no device node (inventory, provider walk, getfsstat/fstatfs vs st_dev,
  SHARED proof for the medium holding a folder).
- CI run 48033693609 (eb28608): native tests PASS on macos-15 arm64 with
  Python 3.11 and 3.14 (real IOMedia inventory stable, lookup by BSD name,
  provider walk to the registry root, getfsstat/fstatfs fsid equal to
  st_dev, discovery without opening a node, SHARED proof for the medium
  holding a folder); all 8 jobs green.
- NOT RUN: abi_check.c with the macOS SDK, raw reads of an attested DMG
  (G5, manual workflow), Intel runner, APFS container qualification,
  FileVault/T2 behaviour, Disk Arbitration enrichment (P1).

## R09 — Qualification and release candidate — DONE_LOCAL

- Version `3.0.0a1`; package metadata: Alpha status, Linux/Windows/macOS
  classifiers, description no longer Linux-only.
- `package.yml`: wheel and sdist built once (no secret, cache off),
  manifests and METADATA version checked, SHA-256 recorded, the same files
  installed in fresh environments on the three OS and smoked outside the
  checkout by `scripts/qualification/artifact_smoke.py` (entry points,
  metadata, CSS, headless app mount, real image open/search/preview/save
  with exact bytes and source hash unchanged).
- README rewritten (alpha banner, install without sudo, permissions per OS,
  destination check, support table, limitations); CHANGELOG for 3.0.0a1.
- Gate record G0–G7, evidence and release plan: `docs/v3/QUALIFICATION.md`.
  Decision: 3.0.0 stable NO GO (native raw fixtures and real-terminal smoke
  NOT RUN); 3.0.0a1 alpha ready for the maintainer's review.
- Not changed on purpose: publication workflows (secrets, maintainer
  decision), no tag, no release, no upload.

## R09 — Native qualification in CI and gate closure — DONE (CI)

Every proof below ran on each push to `v3` (`pytest.yml`, `package.yml`; see
"Cheaper CI" for the current rule);
nothing is manual. Record and decision: `docs/v3/QUALIFICATION.md`.

- Runners: ubuntu-24.04 (x86-64, arm64), windows-2025 (x64),
  windows-11-arm (ARM64), macos-15 (arm64), macos-15-intel (x86-64).
- `lint` job: ruff, then pyright strict on the product and the
  qualification scripts for Linux, Darwin and Windows (three passes: the
  stdlib stubs ignore per-environment platforms).
- `abi` job: `abi_check.c` compiled against the real SDK headers for the
  native and the other architecture; product ctypes layouts and constants
  asserted on the native one (`product_abi.py`).
- `native-raw` job (`scripts/qualification/native/bench.py`), as root or
  an elevated token, on fixtures the job creates and attaches read-only,
  attested before any open:
  - 64 MiB GPT disk: whole disk and raw partition read in full and
    compared, EOF and alignment, search and save with the UNKNOWN →
    consent path; then an ordinary account (sudo user, or a fresh Windows
    standard account through Secondary Logon, credentials in masked
    environment variables) is refused the disk and searches an image;
  - disk of more than 8 GiB (sparse raw image, or dynamic VHD on Windows,
    under 1 MiB on disk; `large_fixtures.py`): markers around 2**31, 2**32
    and 8 GiB compared, 4096-byte sectors on Linux, full search;
  - fixture files unchanged after detaching.
- `package.yml`: the installed command is also run in a real terminal
  (`terminal_smoke.py`: pty on POSIX, ConPTY through ctypes on Windows),
  searched, quit with exit code 0, terminal modes restored.
- Product: technical devices (`ram`, `zram`, `loop`) are flagged
  `SourceDescriptor.technical` and hidden behind Ctrl+T on the source
  screen (the loop fixture needs them; users rarely do); empty devices are
  not listed. The Linux qualification driver uses `build_controller`
  instead of a parallel wiring.
- Removed: `scripts/run_tests_anywhere.py`, `tests/conftest.py`, the
  `incremental` and `native_device` markers (the native tests now run in
  CI on their runner).
- Code review: long functions split into named steps, each checked
  against the previous version on random inputs (topology closure,
  grouped scanner, scan admission, sysfs snapshot, regular-file save,
  POSIX and Windows destinations, native fixture generator, attestation,
  architecture guard).
- Gates: G0–G6 PASS on the announced scope; G7 PASS up to publication
  (tag and upload are the maintainer's decision).

## R09 — Audit against the reference, point by point — DONE (CI)

Each requirement of the reference was checked against the code ("is it
implemented, and completely?"). Gaps found and closed:

- Display: every label, mount point, query echo, preview and saved path
  goes through `printable_line` / `printable_block` / `printable_label`:
  control characters, NUL and invalid UTF-8 are shown (·, U+FFFD, `\xNN`),
  never hidden or interpreted by the terminal.
- Destination picker: typed path, Up, places (home, `/media`, `/run/media`,
  `/mnt`, `/Volumes`, every Windows drive) filtered off the UI thread; any
  folder of another disk is reachable.
- Selection editing: Remove block, and an explicit "start a new
  selection" when a block of another source or session is added; the
  selection lookup is now scoped to the session (a block of an old session
  no longer looks selected).
- `--debug`: the redacted in-memory log is printed on stderr at exit.
- UI checklist of the reference (`tests/ui/test_screens.py`): paste and
  `?` in the query, start guards, Tab/Shift+Tab, 40×12 and 80×24 with
  resize, literal device names, NUL-only block saved exactly, offsets,
  remove and discard, retry after a failed save, picker, quit during a
  4 GiB sparse scan. Real terminal smoke: keyboard help, a non-ASCII
  query, resizes.
- Native bench, new scenarios on every runner (§27.6, §30.7, §24.7):
  - FS-MOUNT: a fresh ext4 / NTFS / APFS filesystem is formatted, files
    are written, deleted and replaced through the file API, the disk is
    reattached read-only and each marker is searched; hits must equal an
    independent oracle of the disk bytes (first match per display block),
    the live marker must be found, deleted/old markers are observations;
  - RAW-CHANGE: a descriptor listed before its disk was detached must be
    refused once another disk is attached;
  - Linux read error: a device-mapper device of `zero` and `error`
    targets only (no backing disk); reads touching the bad range fail,
    the search ends FAILED with the frontier before it.
- Performance (§11.5, §31.6): `scripts/qualification/perf_bench.py`
  compares v3 with v2 (`639d706`, Linux) on no-hit / rare / frequent
  images, one process per measurement (time, CPU, peak RSS, read
  syscalls, preview latency); CI job `performance` on the three OS, which
  fails on a wrong result, never on a timing.
- Mutation (§28): a first hand-written campaign (54 mutants) found 19
  missing tests, all added. It was then replaced by `mutmut` on the pure
  core (1773 mutants, weekly workflow `mutation.yml`, report of the
  survivors in the job summary); its first run showed more holes, covered
  by new tests (killed 1352 → 1400). Audit tool, not a gate.

## R10 — Improvements after the P0 gates (maintainer's request: no release yet)

### Search through unreadable ranges (reference §24.4, P1 opt-in) — DONE_LOCAL

- `search/tolerant.py`: a second scanner, started only by the user after a
  scan failed on a media read error (`u` on the search screen, confirmation
  that warns about failing disks and points to an imaging tool). The normal
  scan is unchanged and still fails fast.
- A window that fails with `READ_ERROR` is split in two aligned halves, left
  first, down to the read unit (logical sector, 512 bytes for a file); each
  range is requested once; a unit that still fails is a gap. Before any
  split the source must still be valid (forced health check) and no stop
  may be pending (the read error is then the outcome).
- Matcher over contiguous segments: first match per display block, same
  hits and previews as the normal scan without errors (tested against it),
  no match across a gap, nothing invented for a gap, previews cut by a gap
  flagged `clipped`. Single-line queries only.
- Bounds: 64 child reads per window, 256 in total, 16 failed windows, 128
  unreadable units, 15 s of isolation per window.
- Outcome `COMPLETED_WITH_GAPS` with the merged ranges in
  `RunSnapshot.unreadable`; the screen shows "Unreadable: N ranges · B bytes
  skipped".
- Raw short transfer: a block device returns a positive short count when a
  later sector of the request failed (Linux). It is now a `READ_ERROR` at the
  first byte not returned (was `SHORT_READ`), still never stitched.
- Proof: oracle of the reference prototype (2 500 random sources with bad
  units, previews, gap list), equivalence with the normal scan, split order,
  bounds, Pilot test through the TUI; native bench on Linux: the
  device-mapper device with an `error` range is searched again skipping it.

### Search encodings (reference §6.3, §15, Q09) — DONE_LOCAL

- `search/models.Encoding`: UTF-8 (default), UTF-16 LE, UTF-16 BE,
  Windows-1252, hexadecimal bytes. Chosen explicitly next to the query (no
  detection: a disk has no single encoding). Lines are split before encoding,
  no byte order mark, a UTF-16 match may start at an odd offset.
- `text.TextForm` (codec, unit, parity): results, the block view and the text
  export decode with the encoding of the search, on the parity of the hit the
  navigation started from (absolute offsets, kept while moving between
  blocks). The binary export stays the exact bytes.
- Proof: query bytes per encoding and typed rejections (unencodable text,
  malformed hex), parity decoding, text export per block encoding, headless
  route with UTF-16 text at an odd offset saved as text, Pilot test of the
  selector, result row and block view.

### Linux destination proof for ext3/ext4 and XFS (reference §29.4, R10 (b)) — DONE_LOCAL

- The filesystem node of an ext3/ext4 mount is complete when jbd2 lists its
  journal as `/proc/fs/jbd2/<data device>-<inode>` (an inode of the data
  device). An external journal is listed under its own device name, a
  missing journal gives no entry: both stay UNKNOWN.
- XFS is complete when its options show neither `logdev=` nor `rtdev=`: the
  kernel needs them to use an external log or realtime device, and prints
  them in the mount table.
- Unprivileged, read-only evidence; a proven journal never hides a shared
  disk (the data device chain is unchanged). Checked on a real machine
  (`dm-1-8`, `nvme0n1p2-8`) and in the native bench on the ext4 fixture.

### Linux destination proof through LVM and dm-crypt (reference §15.3, §29.6) — DONE_LOCAL

- An LVM or dm-crypt mapping (UUID prefix `LVM-` / `CRYPT-`, readable by
  everyone) is complete when all its `slaves` are verified. Kernel sources
  read from 5.15 to master: every device opened by a table is linked in
  `slaves` and a failed link fails the table; the `dm` directory holding the
  UUID is created after the links; none of the targets read (linear, stripe,
  raid, thin, cache, writecache, integrity, crypt, vdo) opens a device
  another way.
- Exception found on the way: `snapshot-origin` declares only its origin,
  while each write copies old data to the snapshot's storage, possibly on the
  source disk. A volume backed by a `-real` device stays UNKNOWN.
- md, multipath, partitions of a mapping and loop devices stay UNKNOWN.
- Proof: synthetic stacks (weakest layer, spanning volume, broken link,
  snapshot); native bench with real LVM and LUKS volumes on two loop
  devices, which also measures the writes reaching the snapshot's disk. A
  loop device is never a terminal, so DISJOINT itself is only synthetic.

### Btrfs destinations (reference §15.3, P1) — DONE_LOCAL

- Defect fixed: a Btrfs directory reports the anonymous number of its
  subvolume, never the one of the mount table, so its observation always
  failed. A Btrfs folder on the source disk only asked for a confirmation; it
  is now refused.
- `platforms/linux/btrfs.py`: filesystem identifier and device count from the
  directory descriptor (`BTRFS_IOC_FS_INFO`, unprivileged), devices from
  `/sys/fs/btrfs/<identifier>`. Complete only when the device count, the links
  and the member entries agree, nothing is missing or being replaced and no
  exclusive operation runs; read again after the device graph, any change is
  UNKNOWN. Verified members are kept even when the list is incomplete.
- Proof: synthetic (single, multi, missing, replaced, added during the proof,
  refused request, count mismatch); native bench on two loop devices with a
  subvolume; request code and structure size checked against the SDK.

### Windows virtual disks (reference §19.5, P1) — DONE

- A mounted VHD, VHDX or ISO is followed to the disks of the volume holding
  its file (`GetStorageDependencyInformation`, query-only handle): saving next
  to the file of the source, or into a virtual disk stored on the source, is
  refused instead of asking for a confirmation. Nested virtual disks are
  followed too.
- Only positive: a virtual disk is never proven distinct, whatever the answer.
- `platforms/windows/dependency.py`: an address of the reply is only followed
  inside the reply, after the rows; bounded; file paths are not read.
- Proof: synthetic replies (addresses, counts, versions, budgets, 5 000 damaged
  replies) and disk graphs; on Windows Server 2025 x64 and Windows 11 ARM64,
  SDK layout checks, and the bench finds the volume of the fixture file (run
  51984811945).
- The first native run failed: Windows leaves out the final backslash that its
  documentation gives to the host volume. Both forms are accepted.

### Cheaper CI — DONE

- One job per machine (`platform.yml`: tests, SDK layouts, native bench)
  instead of four; static checks, then Linux, then Windows and macOS.
- `ci_scope.py` chooses the machines from the architecture: the guard now
  refuses code that depends on the system outside `platforms` and
  `bootstrap`, so a change elsewhere is proven on Linux alone. An adapter
  concerns its system, a shared one the systems whose adapters use it.
  Windows and macOS repeat only the tests of what depends on the system. The
  picker's shortcut folders moved to `platforms/places.py` for this.
- Compared with the last successful run, so a failed or cancelled run leaves
  nothing unproven. Unclassified files run everywhere. A change of what users
  install runs every test on the three systems; one of development tools
  runs on Linux only. Documentation alone runs nothing.
- Every test, Python version and architecture: manual run, or `[full ci]` in
  the pushed commit message; required before a merge or a release.
- Known limit: a difference of the interface between systems (Textual,
  terminal, timing) after an interface change shows up at the full run only.
- Mutation testing no longer runs on a push: weekly on `main`, or locally.
- The repository is public and uses standard runners: these runs are free. The
  gain is the time to wait for a result.

### Finding and keeping text faster — DONE_LOCAL

- Case can be ignored (`search/needle.py`), accents and other alphabets
  included, in the encoding of the search. A letter whose other case has
  another length only matches as typed: the overlap between two reads relies
  on it. Compared with every spelling listed one by one, in both scans.
  Measured in memory: 340 to 540 MiB/s, against 970 to 1,200 for the exact
  search, whose path is unchanged. A regular expression alone: 40 to 80.
- A whole text file is selected from any of its blocks
  (`application/surroundings.py`): the text is followed until an empty block,
  binary data or the zeros that end a file, on the preview worker, within the
  budget of the selection. All the blocks are added, or none.
- The text export joined every block with a line break (reference §16.5, kept
  from v2): it cut a line and lost a letter written on two blocks.
  Consecutive blocks are now one text, without the zeros of the end.
- Results are filtered by words and identical ones grouped
  (`application/result_view.py`), 1,000 per poll: about 10 ms at worst,
  2.5 s for the 50,000 results that are kept at most.
- Proven locally only (Linux); the full CI has not run on these changes. Its
  last job, macOS 3.11, failed at `0ce158d` on a test that measured cards
  still sliding in; the test now waits for the end of the animation.

### Smooth on every screen — DONE_LOCAL

- Measured on each screen and transition: what the application sends to the
  terminal, then the images of the demo. The recording was faithful; the
  application was not smooth.
- The search held the interpreter: it now waits while an image is drawn
  (`application/priority.py`, at most 50 ms per read). Images during a search:
  13 per second before, 23 to 29 after (two runs each). The search pays for
  it: about 4 % on a disk of 666 MiB/s (665 to 640 MiB/s), more when the disk
  is not the limit (740 to 560-670 MiB/s, from memory).
- The large count laid the whole screen out at each step of its animation,
  and the footer was built several times for one change.
- Parts of a screen light up instead of sliding: a terminal moves things by
  whole lines, and each step laid the screen out. A screen appears once it is
  whole, never through black.
- Full garbage collections, up to 150 ms each, leave out what is loaded and
  are asked for ten times less often.
- Not solved: opening a screen takes 100 to 200 ms, the time Textual needs to
  build its widgets.

## Deviations from the reference (deliberate, with their reason)

| Reference | v3 | Reason |
|---|---|---|
| §32.2 names `binary_scanner.py`, `search_engine.py` | `search/scanner.py`, `search/engine.py` | the package already says "search"; same responsibilities and dependency rules (architecture guard) |
| §32.2 `platforms/<os>/backend.py` + `bindings.py` | `device.py` (backend), `win32.py`/`api.py` and `iokit.py`/`api.py` (ctypes), `wire.py` (pure reply parsers), `sysfs.py`/`mountinfo.py`, `proof.py`, `inventory.py` | the pure parsers are tested without ctypes on every OS; each file has one responsibility |
| §32.2 `application/events.py` | `application/models.py` (snapshots and results) | the controller is polled, it emits no events |
| §32.2 `tests/conftest.py` | none; `tests/unit/<domain>`, `tests/contract`, `tests/ui`, `tests/architecture`, helpers imported explicitly | no global fixture or autouse patch; isolation checked by `check_test_isolation.py` |
| §32.2 `native_storage.yml`, `workflow_dispatch` approved | native steps of `platform.yml`, on each push that concerns the system | maintainer's decision: qualification is automatic; it only touches fixtures the job creates and attests |
| §15 / §20 scan chunk 8 MiB | 1 MiB | finer stop/pause checkpoints; measured faster than v2 with 8 MiB on every set (`perf_bench.py`) |
| §16.5 text export joins the blocks with LF | only blocks that do not follow each other | a recovered file was cut in the middle of a line |
| §24.4 isolation budget exhausted → PARTIAL with an unknown suffix | FAILED with `READ_ERROR_LIMIT` ("too many unreadable ranges"), frontier kept | the user sees a stop with its reason and advice (image the disk); results so far stay available, the frontier shows how far the search went |
| §24.4 a short transfer is never a candidate for isolation | a positive short raw transfer is a `READ_ERROR` at the first missing byte | Linux returns the bytes read before a failed sector instead of EIO; without this, a bad sector inside a window could never be isolated. No stitching: the halves are new requests |
| §21 Add refused while a save runs | Add allowed; the save keeps the selection version it started with and the outcome records it | the selection is versioned: a save never mixes two versions, and reading results is not blocked by a slow destination |

## Known anomalies to close (reference §20.3, §2.1, §24)

| ID | Lot | Status |
|---|---|---|
| V8-A14 order-dependent tests / vacuous assertion | R01 | DONE |
| V8-A12 implicit debug FileHandler in temp dir | R02 | DONE |
| import chain pulls `fcntl` / `geteuid` (Windows import failure) | R02 | DONE |
| V8-A3/A4/A5 metadata not from the same handle, dir/FIFO accepted | R03 | DONE (v2 path removed in R05) |
| V8-A8/A9/A10, V12-A1/A2 stop, validation, converter hang, progress | R04 | DONE (engine/controller; UI tests in R05) |
| V8-A15 fatal traceback with locals | R02 | DONE |
| V8-A1/A2/A6/A7/A11/A13 save, symlink, IDs, markup, paste | R05 | DONE (export service + destinations, O_NOFOLLOW, run/page-scoped row IDs, markup off + sanitized display, multi-line TextArea query) |
