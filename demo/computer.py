"""RecoverPy on the computer of the demo, which has disks of its own.

Only the list of disks is made up: no disk of the computer that records is
listed nor opened. The disk that is searched is a file holding a real
filesystem, and RecoverPy searches it, reads it and saves from it with its usual
code.

Usage: computer.py DISK_FILE [ARGUMENT OF RECOVERPY...]
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from typing import NamedTuple

from recoverpy import bootstrap, cli
from recoverpy.lib.application.controller import Controller
from recoverpy.lib.export.service import ExportService
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.platforms.posix import PosixDestination
from recoverpy.lib.storage.contracts import NativeTransport, OpenedTransport
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.models import (
    AccessState,
    DiscoveryReport,
    MountState,
    Observation,
    SourceDescriptor,
    SourceKind,
)
from recoverpy.lib.storage.service import StorageService
from recoverpy.lib.storage.topology import Graph, Node, Proof, prove

GIB = 1 << 30


class Disk(NamedTuple):
    label: str
    kind: SourceKind
    size: int
    filesystem: str | None = None
    mount: str | None = None
    access: AccessState = AccessState.AVAILABLE


SYSTEM, SEARCHED = "nvme0n1p2", "nvme1n1p2"
DISKS = (
    Disk("nvme0n1", SourceKind.PHYSICAL_DISK, 477 * GIB),
    Disk("nvme0n1p1", SourceKind.PARTITION, GIB, "vfat", "/boot/efi"),
    Disk(SYSTEM, SourceKind.PARTITION, 476 * GIB, "ext4", "/"),
    Disk("nvme1n1", SourceKind.PHYSICAL_DISK, 932 * GIB),
    Disk("nvme1n1p1", SourceKind.PARTITION, 929 * GIB, "ext4", "/media"),
    Disk(SEARCHED, SourceKind.PARTITION, 3 * GIB, "ext4", "/data"),
    Disk("sda", SourceKind.PHYSICAL_DISK, 58 * GIB),
    Disk("sda1", SourceKind.PARTITION, 58 * GIB, "exfat"),
)
READ_AHEAD_SECONDS = 0.1
BYTES_PER_SECOND = 0.65 * GIB  # an ordinary SSD, searched in about 5 seconds


class SteadyDisk:
    """Reads the file at the pace of a disk, whatever the computer that records.

    The empty parts of the file, nearly all of it, are not read but known.
    """

    def __init__(self, transport: NativeTransport, file: str) -> None:
        self._transport = transport
        self._used = _used_ranges(file)
        self._zeros = b""
        self._ready_at = 0.0

    def read_native(self, offset: int, length: int) -> bytes:
        now = time.monotonic()
        # A disk goes on reading while the previous bytes are searched.
        self._ready_at = max(self._ready_at, now - READ_AHEAD_SECONDS) + length / BYTES_PER_SECOND
        if self._ready_at - now > 0.002:  # shorter sleeps are not exact
            time.sleep(self._ready_at - now)
        if any(start < offset + length and offset < end for start, end in self._used):
            return self._transport.read_native(offset, length)
        if len(self._zeros) != length:
            self._zeros = bytes(length)
        return self._zeros

    def observe(self) -> Observation:
        return self._transport.observe()

    def close(self) -> None:
        self._transport.close()


def _used_ranges(file: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    with open(file, "rb") as disk:
        end = 0
        while True:
            try:
                start = os.lseek(disk.fileno(), end, os.SEEK_DATA)
            except OSError:  # nothing but emptiness until the end
                return ranges
            end = os.lseek(disk.fileno(), start, os.SEEK_HOLE)
            ranges.append((start, end))


class DemoDisks(ImageBackend):
    """Lists `disks`; the one named SEARCHED is the file, the others do not open."""

    name = "demo"

    def __init__(self, disks: tuple[Disk, ...] = DISKS, file: str | None = None) -> None:
        super().__init__()
        self._disks = disks
        self._file = file

    def discover(self, generation: int) -> DiscoveryReport:
        return DiscoveryReport(
            generation, tuple(self._describe(disk, generation) for disk in self._disks)
        )

    def _describe(self, disk: Disk, generation: int) -> SourceDescriptor:
        return replace(
            self.describe(f"/dev/{disk.label}", generation),
            backend=self.name,
            source_id=f"demo-{generation}-{disk.label}",
            label=disk.label,
            kind=disk.kind,
            size_hint=disk.size,
            filesystem=disk.filesystem,
            mount_state=MountState.MOUNTED if disk.mount else MountState.UNMOUNTED,
            mount_points=(disk.mount,) if disk.mount else (),
            access=disk.access,
        )

    def open(self, descriptor: SourceDescriptor) -> OpenedTransport:
        if self._file is None or descriptor.label != SEARCHED:
            raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail="demo disk")
        opened = super().open(self.describe(self._file, descriptor.generation))
        disk = SteadyDisk(opened.transport, self._file)
        return replace(opened, kind=descriptor.kind, transport=disk)


class DemoTopology:
    """The home folder is on the other disk: saving there is safe."""

    def prove(
        self, source: tuple[int, ...], directory_fd: int, context: tuple[object, ...]
    ) -> Proof:
        def node(key: str, *parents: str) -> Node:
            return Node(key, parents, complete=True, terminal=not parents)

        graph = Graph(
            [node("nvme0n1"), node(SYSTEM, "nvme0n1"), node("nvme1n1"), node(SEARCHED, "nvme1n1")]
        )
        return prove(graph, SEARCHED, SYSTEM, context)


def controller_of(file: str) -> Callable[[], Controller]:
    def build() -> Controller:
        images = ImageBackend()
        disks = DemoDisks(file=file)
        storage = StorageService({images.name: images, disks.name: disks}, image_backend=images)
        return Controller(
            storage, export=ExportService(PosixDestination()), topology=DemoTopology()
        )

    return build


def main(argv: list[str]) -> int:
    file, *arguments = argv
    bootstrap.build_controller = controller_of(file)  # type: ignore[assignment]
    return cli.main(arguments)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
