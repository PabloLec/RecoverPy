# Changelog

## 3.0.0 — 2026-12-31

RecoverPy 3 is a rewrite: it runs on Linux, Windows and macOS, searches faster, reads
devices without any external command, and never saves on the disk being recovered without
telling you. The interface is new too.

### Added

- A new interface: every screen has its actions as buttons and keys, works with the mouse,
  and shows the search as it goes on: a map of the disk, speed, time left.
- Windows and macOS support. Disk image files work on all three platforms
  without administrator rights.
- Native device backends with no external command: Linux (sysfs, procfs,
  block ioctls), Windows (Win32 device interfaces, volume GUID paths, disk
  extents) and macOS (IOKit, `/dev/rdisk`, DKIOC ioctls). Devices are only
  ever opened read-only.
- Destination check before saving from a device: a folder on the same
  storage as the source is refused; when RecoverPy cannot prove the
  storage is distinct, you confirm that exact situation first. On Linux,
  ext3/ext4 (journal on the same disk) and XFS (no external log) on another
  disk are proven distinct, as FAT and exFAT are, including on LVM and
  dm-crypt (LUKS) volumes; an LVM volume with a classic snapshot is not.
  Btrfs is checked on all its devices: refused when one is on the source
  disk, proven distinct when all are on other disks. On Windows, a mounted
  virtual disk (VHD, VHDX, ISO) is refused when its file is on the same disk
  as the source, or the reverse.
- `--source PATH` fills in a disk image, or a device on Linux and macOS; `--version`. A file dropped on the
  terminal is accepted as terminals paste it, quoted or escaped.
- Multi-line search queries (pasted text keeps its lines).
- Search encodings: UTF-8 (default), UTF-16 LE/BE, Windows-1252, or
  hexadecimal bytes. Results, blocks and text exports are read with the
  encoding of the search; UTF-16 is decoded on the parity of the match.
- Case can be ignored, accents and other alphabets included.
- A whole text file is selected with one key, from any of its blocks: the
  text is followed in both directions until an empty block, binary data or
  the end of a file. It is a proposal: files that touch look like one, and
  a fragmented file is found piece by piece.
- Results can be filtered with other words, and identical ones grouped.
- Pause, resume and stop a scan; results are paged and kept in a bounded
  memory budget.
- After a read error, the search can be run again skipping the unreadable
  ranges (explicit choice, single-line queries). Failing reads are split
  down to a sector, the unreadable ranges are reported, nothing is
  invented for them, and the isolation is bounded.
- A disk unplugged during a search is told as such, not as a disk with bad sectors.
- Hints when a source is refused: missing privileges, and on macOS the
  privacy settings (Full Disk Access).

### Fixed

Compared with 2.3:

- Text exports broke the line, and could lose the letter, that was cut
  between two consecutive blocks. Those are now read as one text, without
  the zeros that fill the end of the last one.
- A save could overwrite a previous export of the same second, including
  with an empty selection. Saves now create a new file exclusively, never
  replace one, and an empty selection cannot be saved.
- A save could follow a symbolic link planted at the output name. The
  output is created relative to a pinned folder without following links.
- After a save, the selection count and the Save button could disagree with
  what was really saved. The selection now has a single owner and is only
  cleared once the file is confirmed; a failed save keeps it.
- A folder or a FIFO could be opened as an image (a FIFO blocked the app).
  Only regular files are images; size and identity come from the opened
  handle, never from a second lookup of the path.
- Stop and pause could be ignored within a chunk; a query made of blanks
  crashed the search worker; a failing decoder could hang the scan at 100 %.
  The engine now checks stop/pause inside chunks, validates queries before
  starting, and never reports a failed scan as completed.
- Device names such as `dm-0` and `dm0` collided, and some names crashed
  the list. Sources get opaque identifiers.
- The Arch package (AUR) had been stuck at 2.1.5, without its dependency.
- Labels and mount paths containing markup or control characters were
  interpreted. They are now displayed literally and sanitized.
- `--debug` wrote a log file at a predictable temporary path. The debug log
  is now kept in memory only.
- An unexpected error printed local variables (possibly recovered data) to
  the terminal, and the exit code was lost. Fatal errors are redacted and
  the exit code is propagated.
- Importing RecoverPy failed outside Linux.

### Changed

- The search reports exact byte offsets; inspection reads blocks from the
  same opened handle and stops if the device changes or disappears.
- Disks are listed with their model.
- A search is read in smaller pieces: pause and stop answer at once.
- Running as root is no longer assumed: each source is opened on demand
  and a refusal is reported for that source only.

### Removed

- The v2 storage, search and save code: it is replaced, with no
  compatibility layer.
