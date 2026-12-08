"""Attest that an attached device is the bench's own fixture, nothing else.

These are pure checks on the transcripts of trusted OS tools (`hdiutil`
plists, the JSON of `windows/attach-vhd.ps1`). They do not authenticate
their input: the caller must have run the trusted tool itself. Anything
malformed, ambiguous or unexpected raises `AttachmentError`, and the bench
then touches no device.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import cast

MAX_ENTITIES = 256
MAX_IMAGES = 1024
WHOLE_DISK = re.compile(r"/dev/disk[0-9]+")
DISK_NODE = re.compile(r"/dev/disk[0-9]+(?:s[0-9]+)*")


class AttachmentError(ValueError):
    """The transcript does not prove the device is the fixture."""


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AttachmentError(message)


def mapping(value: object, what: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise AttachmentError(f"bad {what}")
    return cast("dict[str, object]", value)


def bounded_list(value: object, limit: int, what: str) -> list[object]:
    if not isinstance(value, list) or len(value) > limit:
        raise AttachmentError(f"bad {what}")
    return cast("list[object]", value)


def path_match(value: object, expected: Path) -> bool:
    """`value` names the existing file `expected` (case-insensitively on Windows)."""
    if not isinstance(value, str) or not value or "\0" in value:
        return False
    try:
        found = Path(value).resolve(strict=True)
        wanted = Path(expected).resolve(strict=True)
    except (OSError, ValueError, RuntimeError):
        return False
    return os.path.normcase(str(found)) == os.path.normcase(str(wanted))


# ------------------------------------------------------------------- macOS
def whole_disk(record: object) -> str:
    """The single `/dev/diskN` of an `hdiutil` record whose other nodes are
    all its own slices (`/dev/diskNsM`)."""
    entities = mapping(record, "attachment record").get("system-entities")
    nodes: list[str] = []
    for entity in bounded_list(entities, MAX_ENTITIES, "entities"):
        node = mapping(entity, "entity").get("dev-entry")
        if node is None:
            continue
        if not isinstance(node, str) or DISK_NODE.fullmatch(node) is None:
            raise AttachmentError("bad BSD node")
        nodes.append(node)
    wholes = [node for node in nodes if WHOLE_DISK.fullmatch(node)]
    check(len(wholes) == 1, "one whole disk required for this fixture")
    root = wholes[0]
    own_slice = re.compile(re.escape(root) + r"(?:s[0-9]+)+")
    check(all(node == root or own_slice.fullmatch(node) for node in nodes), "unrelated partition node")
    return root


def mac_attestation(attachment: object, info: object, fixture: Path) -> str:
    """The whole disk `hdiutil attach` reported, confirmed by `hdiutil info`
    as the only image backed by `fixture`."""
    root = whole_disk(attachment)
    images = bounded_list(mapping(info, "hdiutil info").get("images"), MAX_IMAGES, "images")
    backed = [image for image in images
              if path_match(mapping(image, "image").get("image-path"), fixture)]
    check(len(backed) == 1, "fixture backing association ambiguous")
    check(whole_disk(backed[0]) == root, "changed device association")
    return root


# ----------------------------------------------------------------- Windows
def win_attestation(
    report: object, fixture: Path, size: int, partition_style: str, *, read_only: bool = True
) -> int:
    """The disk number of the VHD backed by `fixture`, attached read-only
    (writable only for the filesystem preparation), neither boot nor system,
    of the expected size and partition style (`GPT`, or `RAW` for a disk
    without a partition table)."""
    report = mapping(report, "report")
    check(path_match(report.get("image_path"), fixture), "wrong VHD backing path")
    check(report.get("attached") is True, "not attached")
    check(report.get("is_boot") is False and report.get("is_system") is False
          and report.get("is_read_only") is read_only, "unsafe disk flags")
    check(type(report.get("size")) is int and report["size"] == size, "wrong virtual size")
    check(report.get("partition_style") == partition_style, "unexpected partition style")
    number = report.get("disk_number")
    if type(number) is not int or not 0 <= number < 0xFFFFFFFF:
        raise AttachmentError("bad disk number")
    return number
