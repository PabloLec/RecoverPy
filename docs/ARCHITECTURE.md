# Architecture

RecoverPy reads a disk as bytes, searches them, and copies what the user selects
into a new file. Two promises shape the code: **the source is never written**, and
**nothing is said to be done that is not**.

## The parts

```
cli → bootstrap → ui ⇄ application (Controller) → search, storage, export
                                                        ↑
                                       platforms: linux, windows, darwin
```

| Package | Role | May depend on |
|---|---|---|
| `cli.py`, `bootstrap.py` | Arguments; choice of the platform, wiring | everything |
| `ui/` | Textual interface. Shows snapshots, sends commands | models, the controller |
| `lib/application/` | The controller and its threads | `search`, `storage`, `export`, `text` |
| `lib/search/` | Query, scanner, one run of a search, bounded results | models and contracts of `storage` |
| `lib/storage/` | Sources, sessions, reads, health, proof of distinct storage | nothing |
| `lib/export/` | Selection, rendering, save | models of `storage`, `text` |
| `lib/platforms/` | One adapter per system, the only native code | contracts of `storage` and `export` |
| `lib/text/` | Bytes and names made safe to show | nothing |

`scripts/qualification/architecture_guard.py` enforces this table in CI: imports
between packages, native libraries, commands (none), direct input/output, and code
that asks which system runs. The CI relies on it to choose its machines: a change
outside `platforms` and `bootstrap` cannot behave differently on another system.

## One search, step by step

1. **Discovery** lists the devices without opening any.
2. **Opening** happens on its own thread. The identity and size come from the opened
   handle and are compared with what was listed: a device that took the place of
   another is refused.
3. **The session** (`storage/session.py`) is the only owner of the handle. The scan and
   the block view take turns; the identity is checked again as reads go on, and a
   source that changed ends the session.
4. **The scan** (`search/scanner.py`) reads 1 MiB at a time, with an overlap: a match
   across two reads is found. It gives at most one result per block.
5. **Results** go through a bounded pipe (`search/result_pipe.py`): 50,000 at most, then
   the search waits for the user instead of dropping any.
6. **The selection** holds copies of the bytes that were shown, 16 MiB at most. It outlives
   the source.
7. **The save** (`export/service.py`) creates a new file, never follows a link at its
   name, syncs it, then checks it is where it was asked. Partial and unconfirmed saves are
   told as such, and the file is kept.

### Threads

Every method of `Controller` returns at once. The interface calls `poll()` twenty times
a second and gets an immutable snapshot. Opening, scan, block view, discovery, save and
closing each have a thread, owned and waited for: the process exits once they have all
returned.

Python runs one thread at a time, so the search waits while an image is drawn
(`application/priority.py`, 50 ms at most per read). It costs about 4 % of speed on a disk
of 666 MiB/s.

### Errors

`storage/errors.py` turns native codes into categories, by system and by stage, never from
the text of a message. An error holds no path, no searched text and no recovered
byte: it can be shown and logged. An unexpected exception ends the application with a
fixed message, because a traceback would print recovered data.

## Is the destination on another disk?

Saving on the source can destroy what is being recovered. Before the file is created, and
again before its first byte, `storage/topology.py` compares the physical devices behind the
source and behind the folder:

- **shared**: refused;
- **distinct**: allowed, only when every layer is known down to the hardware;
- **unknown**: the user confirms this exact situation, and is asked again if it changes.

What each system can prove:

| | Proven distinct | Why the rest is unknown |
|---|---|---|
| Linux | FAT, exFAT; ext3/ext4 whose journal is an inode of the same device (jbd2); XFS without `logdev=` or `rtdev=`; Btrfs with all its members present; these on LVM or LUKS | A volume with a classic snapshot also writes to the snapshot's disk. md, multipath and loop devices do not show all their devices |
| Windows | A volume on directly attached disks (SATA, NVMe, USB) | A virtual disk is only ever used to refuse: it is followed to the disk that holds its file. Storage Spaces hide theirs |
| macOS | FAT and exFAT on another disk | An APFS container does not tell all its devices |

## Choices worth knowing

- **Reads of 1 MiB**, not more: pause and stop answer at once, and it is as fast.
- **Unreadable ranges are skipped only on request.** A failing disk may not survive the
  retries. A window that fails is split down to a sector; no match crosses a gap; the
  effort is bounded.
- **An image file is read as plain bytes.** A VHD, VMDK, QCOW2 or DMG is not unpacked: the
  system must attach it first.
- **A source is never opened again by itself.** If a device is removed and another takes its
  name, the session stops, and the old entry is refused until the list is refreshed. A mounted
  filesystem keeps writing: a preview may differ from what the search read.
- **Ignoring case keeps the length of the match.** A letter whose other case takes more bytes
  (`ß`, `SS`) only matches as typed: the overlap between reads relies on it.
- **UTF-16 is decoded on the parity of the match**: on a disk it may start at an odd offset.
- **Selecting a whole file is a proposal.** Its blocks are followed until an empty one, binary
  data, or the zeros that end a file. Files that touch look like one. In UTF-16 and
  Windows-1252 almost any byte is a letter: the bar is higher there, or compressed data would
  pass for text.
- **A text export joins consecutive blocks without a separator**: a line cut between two
  blocks is whole again.
- **Screens light up, they do not slide.** A terminal moves things by whole lines, and each
  step would lay the screen out again.
- **Textual is pinned.** `ui/app.py` overrides a private hook, to print no traceback:
  `tests/unit/test_fatal_error.py` must pass before the version changes.

## Tests

| Where | What |
|---|---|
| `tests/unit/` | Each package alone; the adapters against fake systems, on any system |
| `tests/contract/` | Images and destinations on real files |
| `tests/ui/` | The interface driven by keys and clicks, on real images. The devices of the machine are out of reach |
| `tests/architecture/` | The guard, and imports without side effects |
| `scripts/qualification/native/` | Real devices, in CI only: see [QUALIFICATION.md](QUALIFICATION.md) |

Many rules are checked against an independent, slower implementation: the scanner, the
skipped ranges, the case, the proof of distinct storage. `mutmut` changes the core each
week and lists the mistakes that no test notices.
