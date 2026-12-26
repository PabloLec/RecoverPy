<div align="center">
  <img src="docs/assets/logo.svg" alt="RecoverPy" width="auto">
  <h2>RecoverPy</h2>
  <em>Search disks, partitions and disk images for lost or deleted text, block by block.</em>

  <br><br>
  ![GitHub release](https://img.shields.io/github/v/release/pablolec/recoverpy?style=flat-square)
  ![License](https://img.shields.io/github/license/pablolec/recoverpy?style=flat-square)
  ![Downloads](https://static.pepy.tech/personalized-badge/recoverpy?period=total&units=abbreviation&left_color=grey&right_color=red&left_text=downloads)
  ![Tests](https://github.com/PabloLec/recoverpy/actions/workflows/pytest.yml/badge.svg?branch=main)
</div>

---

> **RecoverPy 3 is an alpha.** It now runs on Linux, Windows and macOS, on x86-64
> and arm64. Searching disk image files is qualified on all three; reading
> devices directly is qualified on a disk attached by the OS (loop device,
> hdiutil, VHD), not yet on physical hardware (see [Support](#-support)).
> Do not rely on it as your only copy of a recovery.

## 🎬 Demo

<p align="center">
  <img src="docs/assets/demo.gif" alt="RecoverPy lists the disks of a computer, finds on one of them the .env file that was just deleted, by the name of a variable, and saves it on another.">
</p>

<p align="center"><sub>A file really deleted from an ext4 filesystem, on a demonstration computer, recorded by <a href="demo/demo.tape">a script</a>.</sub></p>

## 🔎 Overview

When a file is deleted, its metadata disappears first. The underlying disk blocks often remain intact until they are reused.

RecoverPy reads a disk, a partition or a disk image as a raw byte stream and searches it for the text you remember. If the blocks have not been overwritten, fragments of deleted files can still be located by their content.

It lets you inspect matching blocks, move to adjacent ones, and save exactly the bytes you selected.

If the blocks are gone, recovery is impossible. If they are still there, RecoverPy helps you retrieve them.

## 🧭 What you can do

* Search a disk, a partition, a volume or a disk image file for a string (multi-line), written in UTF-8, UTF-16 (little or big endian, as on Windows), Windows-1252, or given as hexadecimal bytes, with or without regard to case.
* Filter the results with other words, and count identical ones once.
* Inspect the block where each match is found; move to the previous and next blocks.
* Select blocks one by one, or a whole text file at once, and save them as text or as the exact bytes, in a new file.

RecoverPy does not interpret filesystem structures or restore file names. It does not decrypt, repair or write anything on the source.

## 📦 Installation

Requirements: Python 3.11 or newer on Linux, Windows or macOS. Nothing else: no system command is called at runtime.

```bash
uv tool install --prerelease allow recoverpy   # or: python -m pip install --pre recoverpy
```

Install RecoverPy **before** you need it, and never on the disk you want to recover: installing or caching anything there may overwrite the data you are looking for.

## ▶️ Usage

```bash
recoverpy                        # pick a device or open an image file
recoverpy --source disk.img      # pre-fill a disk image to search
recoverpy --debug                # print a redacted technical log on exit (never written to disk)
```

1. Choose a source: a device from the list, or an image file (<kbd>Ctrl</kbd>+<kbd>O</kbd>). Loop devices, RAM disks and other technical devices are listed on demand (<kbd>Ctrl</kbd>+<kbd>T</kbd>).
2. Enter a distinctive search string and press <kbd>Enter</kbd>.
3. If there are many results, filter them (<kbd>F</kbd>) or group the copies (<kbd>G</kbd>).
4. Open a result (<kbd>Enter</kbd>), then select its whole file (<kbd>F</kbd>), or move between blocks (<kbd>←</kbd> <kbd>→</kbd>) and select the useful ones (<kbd>A</kbd>).
5. Save (<kbd>S</kbd>) into a folder **on another disk** than the source.

Press <kbd>?</kbd> or <kbd>F1</kbd> anytime for all keyboard shortcuts. A unique identifier, a configuration key or a sentence fragment works better than common words.

### Permissions

Searching an image file you can read needs no special right. Reading a device directly usually does; RecoverPy never elevates itself and tells you when a source is refused.

* **Linux**: run it as root with the path of an installed copy, e.g. `sudo "$(command -v recoverpy)"`.
* **Windows**: start your terminal with *Run as administrator*.
* **macOS**: run it with `sudo` as above. macOS may still refuse a disk until the app running RecoverPy (Terminal, iTerm...) gets *Full Disk Access* in *System Settings › Privacy & Security*. This does not remove encryption.

Avoid `sudo uvx recoverpy`: it downloads and runs code as root on the machine you are recovering.

### Where to save

Saving into the same storage as the source can overwrite what you are trying to recover. For a device source, RecoverPy checks the destination folder before writing:

* same storage as the source: the save is **refused**;
* storage proven distinct: the save goes ahead;
* anything else: you are asked to **confirm** that exact situation.

Proof is conservative. Today a folder is proven distinct on Windows when it lives on another directly attached disk (SATA, NVMe, USB...); on Linux when it is on another disk with a FAT or exFAT filesystem, an ext3/ext4 filesystem whose journal is on that same disk, an XFS filesystem without an external log, or a Btrfs filesystem with no device on the source disk, directly or on LVM or LUKS volumes; on macOS when it is a FAT or exFAT filesystem on another disk (a USB stick, typically). Other filesystems, LVM volumes with a classic snapshot, software RAID, APFS containers, Storage Spaces, disk images and network shares ask for confirmation.

A save always creates a new file and never replaces an existing one.

## ✅ Support

| | Linux | Windows | macOS |
|---|---|---|---|
| Disk image files (`.img`, `.dd`, `.bin`...) | qualified | qualified | qualified |
| Disks, partitions | qualified on an attached disk (loop) | qualified on an attached disk (VHD) | qualified on an attached disk (hdiutil) |
| Volumes / logical views | LVM, device-mapper, loop | volume GUID paths | APFS volumes and containers (raw view) |
| Destination check | block devices + mount table | volume extents + bus type | IOKit providers + `fstatfs` |
| Architectures tested | x86-64, arm64 | x86-64, arm64 | arm64, x86-64 |

"Qualified" means the whole route runs in CI on that OS and architecture. For image files: open, search, inspect, save and source unchanged, from the built wheel and sdist, also launched in a real terminal. For devices: a synthetic GPT disk is attached read-only by the OS, attested to be that file, then read in full as a disk and as a partition (every byte, end of media, unaligned reads), searched and saved from as an administrator; an ordinary account is refused. A second disk of more than 8 GiB checks reads beyond 4 GiB and up to the last sector. A fresh ext4 (Linux), NTFS (Windows) or APFS (macOS) filesystem, where files were written, deleted and replaced, is searched and every hit compared with an independent byte oracle. On Linux, a device with an unreadable range must end the search as failed, never as complete; searched again skipping unreadable ranges, it must report exactly that range and find every readable block. The test machines' own disks are never opened. Physical hardware (USB, NVMe, SD cards), encrypted volumes and RAID remain to be qualified. When you open a VHD or DMG *file* directly, it is read as plain bytes, not unpacked.

## ⚙️ How it works

The source is opened read-only. The scanner streams it in bounded chunks with an overlap, so a match spanning two chunks is never missed, and records the exact byte offset of every match. Results are kept in a bounded memory budget: a scan can be paused, stopped, and resumed on large sources.

Inspection reads blocks at explicit offsets from the same opened handle. The identity and size of the source are checked again while you work: if the device is unplugged or replaced, the session stops instead of reading something else.

A read error stops the search: results found so far stay available, and the search is never shown as complete. You can then search again **skipping the unreadable ranges** (<kbd>u</kbd>, single-line queries): a range that fails is split down to a sector, the ranges that cannot be read are listed, nothing is invented for them, and no match spans them. Isolation is bounded; a disk with many bad sectors stops the search instead of being read over and over. If the data matters, image a failing disk first with a dedicated tool such as [GNU ddrescue](https://www.gnu.org/software/ddrescue/) and search the image.

A source that is still in use changes under the search: a mounted filesystem keeps writing, so results show the bytes as they were when read, and a later preview may differ. Unmount the source, or keep writes to it to a minimum, before searching. RecoverPy never reattaches a source by itself: if a device is removed and another one takes its name, the old entry is refused until you refresh the list (<kbd>Ctrl</kbd>+<kbd>R</kbd>), and a session already open stops.

## ⚠️ Limitations

* Deleted is not erased, but **overwritten, trimmed (SSD TRIM) or securely erased data is gone**.
* Fragmented files appear as separate pieces; compressed or encrypted files do not contain your text as-is.
* Encrypted storage (BitLocker, FileVault, LUKS, Apple T2/Apple silicon internal disks) shows ciphertext unless the OS exposes an unlocked view. Recovering the internal disk of a modern Mac is not promised.

## 🤝 Contributing

If you run into a bug or think something could be improved, feel free to open an issue. And if you'd like to work on it yourself, pull requests are always appreciated.

## 🛠 Development

* `recoverpy/ui/` — Textual interface
* `recoverpy/lib/application/` — controller shared by every platform
* `recoverpy/lib/search/` — streaming search engine
* `recoverpy/lib/storage/`, `recoverpy/lib/export/` — sources, sessions, safe saves
* `recoverpy/lib/platforms/` — Linux, Windows and macOS adapters
* `tests/` — unit, contract and UI tests
* `demo/` — the demo above: `demo/record.sh` records it again (needs Docker only)
* `scripts/qualification/` — CI qualification: native raw bench, ABI check, package and terminal smoke tests, architecture guard

```bash
uv sync --dev
uv run pytest -q
uv run recoverpy --source some.img
uv run ruff check recoverpy scripts tests
uv run pyright
python scripts/qualification/architecture_guard_v3.py .
```
