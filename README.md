<div align="center">
  <img src="https://raw.githubusercontent.com/PabloLec/RecoverPy/main/docs/assets/logo.svg" alt="RecoverPy" width="auto">

  <h3>Deleted a file? Its content may still be on the disk.</h3>
  <em>Search a disk for what you remember of it, and save what is left.</em>

  <br><br>
  ![GitHub release](https://img.shields.io/github/v/release/pablolec/recoverpy?style=flat-square)
  ![License](https://img.shields.io/github/license/pablolec/recoverpy?style=flat-square)
  ![Downloads](https://static.pepy.tech/personalized-badge/recoverpy?period=total&units=abbreviation&left_color=grey&right_color=red&left_text=downloads)
  ![Tests](https://github.com/PabloLec/recoverpy/actions/workflows/pytest.yml/badge.svg?branch=main)
</div>

<p align="center">
  <img src="https://raw.githubusercontent.com/PabloLec/RecoverPy/main/docs/assets/demo.gif" alt="RecoverPy lists the disks of a computer, finds on one of them the .env file that was just deleted, by the name of a variable, and saves it on another.">
</p>

When a file is deleted, its content often stays on the disk until something else takes its place. RecoverPy reads the disk directly, finds what you are looking for, and lets you save it somewhere safe.

* 💻 Works on **Linux, Windows and macOS**, on disks, partitions, USB sticks and disk images.
* 🔒 Opens the disk **read-only**, and refuses to save on it.
* 📄 Saves a whole text file at once, or the exact blocks you pick.

## 🚀 Quick start

With [uv](https://docs.astral.sh/uv/), there is nothing to install:

```bash
uvx recoverpy
```

Reading a disk usually needs administrator rights:

* **Linux, macOS**: `sudo "$(which uvx)" recoverpy`
* **Windows**: run `uvx recoverpy` in a terminal opened with *Run as administrator*

> **Just lost a file?** Stop using that disk: anything written to it, even a download, can overwrite your data. If it is your system disk, run RecoverPy from another system, such as a live USB stick.

<details>
<summary>Install it for good</summary>

RecoverPy needs Python 3.11 or newer. Pick one:

```bash
uv tool install recoverpy
pipx install recoverpy
python -m pip install recoverpy
```

Then run `recoverpy`, or `sudo "$(which recoverpy)"` to read disks on Linux and macOS.

</details>

## 🔎 Recover a file

1. **Choose** a disk in the list, or open a disk image.
2. **Type** something the file contained. A name, a key or part of a sentence works better than a common word.
3. **Open** a result to see what surrounds it.
4. **Select** the whole file with <kbd>F</kbd>, or block by block with <kbd>A</kbd>.
5. **Save** with <kbd>S</kbd>, on another disk. RecoverPy refuses to save on the disk you are searching, and asks you when it cannot tell.

Too many results? Filter them with <kbd>F</kbd>, or group the copies with <kbd>G</kbd>. Press <kbd>?</kbd> at any time to see all the shortcuts.

You can also give the source directly:

```bash
recoverpy --source disk.img
```

## ⚠️ What to expect

* **Overwritten data is gone.** On an SSD, deleted data can be erased within moments (TRIM).
* **You search by content**, as text or as hexadecimal bytes, so you need to know a piece of it. Photos, compressed and encrypted files hold no readable words. File names are not recovered.
* **A large file can be scattered** over the disk, and found in several pieces.
* **Encrypted disks** (BitLocker, FileVault, LUKS) must be unlocked first. The internal disk of a recent Mac may stay unreadable.
* **A failing disk** should be copied first, with [GNU ddrescue](https://www.gnu.org/software/ddrescue/) for example. Then search the copy.

RecoverPy is tested on all three systems at every release, with virtual disks. On Linux, it also recovered files from a real USB stick. If something goes wrong with your disk, [tell us](https://github.com/PabloLec/RecoverPy/issues).

On macOS, if a disk is refused even with `sudo`, give your terminal *Full Disk Access* in *System Settings › Privacy & Security*.

## 📚 Going further

* [What is new in version 3](https://github.com/PabloLec/RecoverPy/blob/main/CHANGELOG.md)
* [How it works](https://github.com/PabloLec/RecoverPy/blob/main/docs/ARCHITECTURE.md)
* [What was tested, on which systems and disks, and what was not](https://github.com/PabloLec/RecoverPy/blob/main/docs/QUALIFICATION.md)

## 🤝 Contributing

A bug, an idea, or a file you got back? [Open an issue](https://github.com/PabloLec/RecoverPy/issues). To work on the code, start with the [contributing guide](https://github.com/PabloLec/RecoverPy/blob/main/CONTRIBUTING.md).

RecoverPy is free software, under the [GNU GPL v3](https://github.com/PabloLec/RecoverPy/blob/main/LICENSE).
