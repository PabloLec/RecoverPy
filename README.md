<div align="center">
  <img src="https://raw.githubusercontent.com/PabloLec/RecoverPy/main/docs/assets/logo.svg" alt="RecoverPy" width="auto">
  <h2>RecoverPy</h2>
  <em>Search disks, partitions and disk images for lost or deleted text, block by block.</em>

  <br><br>
  ![GitHub release](https://img.shields.io/github/v/release/pablolec/recoverpy?style=flat-square)
  ![License](https://img.shields.io/github/license/pablolec/recoverpy?style=flat-square)
  ![Downloads](https://static.pepy.tech/personalized-badge/recoverpy?period=total&units=abbreviation&left_color=grey&right_color=red&left_text=downloads)
  ![Tests](https://github.com/PabloLec/recoverpy/actions/workflows/pytest.yml/badge.svg?branch=main)
</div>

---

> **RecoverPy 3** runs on Linux, Windows and macOS, with a new engine and a new interface:
> see [what changed](https://github.com/PabloLec/RecoverPy/blob/main/CHANGELOG.md).

## 🎬 Demo

<p align="center">
  <img src="https://raw.githubusercontent.com/PabloLec/RecoverPy/main/docs/assets/demo.gif" alt="RecoverPy lists the disks of a computer, finds on one of them the .env file that was just deleted, by the name of a variable, and saves it on another.">
</p>

<p align="center"><sub>A file really deleted from an ext4 filesystem, on a demonstration computer, recorded by <a href="https://github.com/PabloLec/RecoverPy/blob/main/demo/demo.tape">a script</a>.</sub></p>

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
uv tool install recoverpy   # or: pipx install recoverpy, or: python -m pip install recoverpy
```

Install RecoverPy **before** you need it, and never on the disk you want to recover: installing or caching anything there may overwrite the data you are looking for.

## ▶️ Usage

```bash
recoverpy                        # pick a device or open an image file
recoverpy --source disk.img      # fill in the disk image to search, or a device (/dev/sdb1)
recoverpy --debug                # print a redacted technical log on exit (never written to disk)
```

1. Choose a source: a device from the list, or an image file (<kbd>Ctrl</kbd>+<kbd>O</kbd>, or drop it on the field). Loop devices, RAM disks and other technical devices are listed on demand (<kbd>Ctrl</kbd>+<kbd>T</kbd>).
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

RecoverPy only says "distinct" when it knows every layer down to the disk. A USB stick in FAT or exFAT is proven on the three systems; so are most ordinary disks on Linux (ext4, XFS, Btrfs, on LVM and LUKS too) and Windows. RAID, APFS, virtual disks and network shares ask for confirmation. [The details](https://github.com/PabloLec/RecoverPy/blob/main/docs/ARCHITECTURE.md#is-the-destination-on-another-disk).

A save always creates a new file and never replaces an existing one.

## ✅ Support

| | Linux | Windows | macOS |
|---|---|---|---|
| Disk image files (`.img`, `.dd`, `.bin`...) | ✅ | ✅ | ✅ |
| Disks and partitions | ✅ | ✅ | ✅ |
| Volumes | LVM, LUKS (unlocked), loop | drive letters, volumes without a letter | APFS volumes and containers, as raw bytes |
| Architectures | x86-64, arm64 | x86-64, arm64 | arm64, x86-64 |

All of this is tested on real systems at every release, with disks that the system attaches from a file: whole disks and partitions, beyond 8 GiB, freshly formatted ext4, NTFS and APFS with deleted files. A real USB stick was also searched and recovered from, on Linux. **Other physical drives, RAID, BitLocker and FileVault have not been through these tests**: they may work, and [reports are welcome](https://github.com/PabloLec/RecoverPy/issues). What was proven and how: [qualification](https://github.com/PabloLec/RecoverPy/blob/main/docs/QUALIFICATION.md).

A VHD, VMDK, QCOW2 or DMG *file* is read as plain bytes, not unpacked: attach it with your system first to search what it contains.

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

Found a bug, or have an idea? [Open an issue](https://github.com/PabloLec/RecoverPy/issues). Pull requests are welcome: [how to work on RecoverPy](https://github.com/PabloLec/RecoverPy/blob/main/CONTRIBUTING.md), [how it is built](https://github.com/PabloLec/RecoverPy/blob/main/docs/ARCHITECTURE.md).

RecoverPy is free software under the [GNU GPL v3](https://github.com/PabloLec/RecoverPy/blob/main/LICENSE).
