# Qualification

What was proven on real systems, how, and what was not. Fakes prove the logic of the
code, never that a system works: this page only counts runs on the system itself.

Everything but the [USB stick](#a-real-usb-stick) runs in CI, on GitHub's machines. A push repeats what its
changes concern (`scripts/qualification/ci_scope.py`). **A full run is required before a
merge or a release**: by hand, or with `[full ci]` in the message of the pushed commit.

## Not qualified

In CI, every device is a file that the system attaches as a disk. These were never tested:

- physical disks on Windows and macOS, and on Linux any other than one USB stick; the bad
  sectors of a real drive; 4Kn media on Windows;
- encrypted volumes: BitLocker, FileVault, the internal disk of a recent Mac (LUKS: only the
  proof of its destination);
- RAID and Storage Spaces;
- a refusal by the privacy settings of macOS.

They may work. Reports are welcome.

## Machines

| Runner | Arch | Python (tests) | Native raw bench | Package smoke |
|---|---|---|---|---|
| ubuntu-24.04 | x86-64 | 3.11, 3.12, 3.13, 3.14 | root, then the runner user | wheel 3.11/3.14, sdist 3.12 |
| ubuntu-24.04-arm | arm64 | 3.13 | root, then the runner user | wheel 3.13 |
| windows-2025 | x86-64 | 3.11, 3.14 | elevated token, then a fresh standard account | wheel 3.11/3.14, sdist 3.12 |
| windows-11-arm | ARM64 | 3.13 | elevated token, then a fresh standard account | wheel 3.13 |
| macos-15 | arm64 | 3.11, 3.14 | root, then the runner user | wheel 3.11/3.14, sdist 3.12 |
| macos-15-intel | x86-64 | 3.13 | root, then the runner user | wheel 3.13 |

The native raw bench (`scripts/qualification/native/bench.py`) only runs on
a disposable runner (`GITHUB_ACTIONS=true`). It creates its fixtures itself,
attaches them read-only (losetup, `hdiutil attach -readonly -nomount`,
`Mount-DiskImage -Access ReadOnly`), attests that the attached disk is backed
by that very file before any open, and detaches it after. No other device of
a runner is ever opened.

## What it proves

1. **64 MiB GPT disk** (two partitions, FAT16 and raw; sha256 `e127094c…`):
   - as the administrator, the whole disk and the raw partition are read
     in full and compared byte for byte, including unaligned reads, a
     read clipped at the end and a refused read past it; health stays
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
3. **Deleted and replaced files on a real filesystem**: a fresh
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
4. **Stale descriptor**: a disk is listed, detached,
   another one attached; opening the old descriptor is refused ("device
   changed" on Linux and macOS, "not found" on Windows), never
   redirected to the new disk.
5. **Unreadable range, Linux only**: a read-only device-mapper
   device built from `zero` and `error` targets (no backing disk, unique
   name and UUID, checked in sysfs before use): reads before and after
   the bad range are exact, every read touching it fails, and a search
   ends FAILED with its frontier before the bad range, never COMPLETED.
   Searched again skipping unreadable ranges, a bad range of 4 KiB is
   reported exactly and every readable block is found; one of 64 KiB stops
   at the bound of the isolation.
6. **Mapped volumes, Linux only**: real LVM and LUKS volumes on two
   fresh loop devices. Both are complete mappings backed by the first disk
   only; once the volume has a snapshot stored on the second disk it is
   incomplete, and a write to it is seen reaching that second disk.
7. **Btrfs, Linux only**: one filesystem on two fresh loop devices,
   destination in a subvolume. Both members are found, and each of them as
   the source makes the destination refused.
8. **Virtual disk host, Windows only**: the volume found
   for the attached fixture VHD is the one holding its file.

The ABI job compiles `abi_check.c` against the real SDK headers on each
runner, for the native architecture and the other one (macOS arm64 and
x86_64; Windows x64 and ARM64), and checks the product's ctypes layouts and
constants (`product_abi.py`) on the native one.

## A real USB stick

By hand, on 2026-12-28: a 32 GB USB 3 stick (Corsair Voyager 3.0), Linux Mint 22 x86-64, the
interface driven as in the tests, the stick open to it for reading only.

- **Whole stick**: read to its last byte at 78 MiB/s, which is the speed of the stick; the
  results on the first 4 GiB were those of an independent search.
- **Deleted files**: on ext4, exFAT and NTFS, a small file, a 55 KB one and one in UTF-16 were
  written, synced and deleted. All nine were found, selected with one key and saved
  identical to the originals. This is where compressed data next to a UTF-16 file was seen to
  come with it; the results are those of the corrected version.
- **Destination**: another partition of the stick is refused, and nothing is written there; the
  internal disk (ext4 on LVM on LUKS) is proven distinct.
- **Disconnected during a search** (switched off by the system): the search fails at once and
  says that the source was removed, the stick leaves the list, the application goes on.

## The interface and the package

- The tests run on every machine above, those of the interface included: search, block view,
  selection and save on a real image, whose SHA-256 must not change.
- `package.yml` builds the wheel and the source archive once, checks their content and
  version, and installs these exact files on every system, outside the repository. The
  installed command then runs in a real terminal (pty, ConPTY): keyboard help, a non-ASCII
  search, resizes, exit code, terminal given back, also after `kill`.

## Performance

`scripts/qualification/perf_bench.py`: 256 MiB of text, files already in memory, median of 3
runs, each in its process. A diagnostic: the job fails on a wrong result, never on a time.

| Machine | No result / 16 results / one every 64 KiB | Peak memory |
|---|---|---|
| ubuntu-24.04 | 0.09 / 0.09 / 0.11 s | 29 to 32 MiB |
| windows-2025 | 0.17 / 0.17 / 0.20 s | 26 to 29 MiB |
| macos-15 | 0.13 / 0.12 / 0.36 s | 30 to 32 MiB |

Memory does not grow with the source. A block is shown in about 1 ms.

## Release

1. Full run green on the commit to merge.
2. Version in `pyproject.toml`, date in `CHANGELOG.md`.
3. A GitHub release whose tag is the version (`3.0.0`) starts `pypi-release.yml`. It runs every
   test, builds the package once, tries it on every system, and sends these very files to PyPI, then updates
   the AUR package. A tag that is not the version stops it; a *pre-release* does not start it.

### Updates of the dependencies

These are released without anyone, as a patch version. Dependabot opens the pull request, a
week after the new version came out; it is merged once its tests pass; then
`auto-release.yml` (`scripts/release.py`) raises the version, writes the changelog, tags, and
starts `pypi-release.yml`, which creates the GitHub release once the package is on PyPI.

- Only what users install counts, so `dependencies` in `pyproject.toml`: a new Ruff or a new
  GitHub action releases nothing.
- A new **major** version of Textual waits for a person: the tests do not see everything.
- If `recoverpy/` changed since the last version, nothing is released: an issue says that a
  release is waiting. A version raised by hand is never tagged by the workflow.
- Every six hours, it runs again what failed, mostly for want of a macOS machine. After
  8 attempts an issue asks for help. A publication that was cancelled stays stopped.

What keeps others out:

- Only pull requests that Dependabot opened from this repository are merged, at the very commit
  that was tested. Those of forks never get a secret or a right to write.
- A new version is a week old before it is proposed, except to fix a vulnerability. A package
  that RecoverPy did not depend on is never released alone.
- There is no PyPI token: PyPI trusts `pypi-release.yml` alone, in the `pypi` environment, that
  GitHub only opens to version tags. The machines that run dependencies have no secret. The one
  that publishes runs neither RecoverPy nor its dependencies, and checks the files against the
  build.
- What builds the package is fixed by hash (`packaging/build-requirements.txt`), actions by
  commit, and only a version tag that is on `main` is published.

To see what it would do, run *Automatic release* by hand: it only tells, unless `act` is
checked. To stop it, disable that workflow in the Actions tab.

### Rehearsals

`test-pypi-release.yml` rehearses the same steps on test.pypi.org. `aur-release.yml`, run by
hand, rehearses the sending to the AUR with the real key, up to the last step. The Arch package
(`packaging/aur/`) is built, installed and started in an Arch container each time
`package.yml` runs.
