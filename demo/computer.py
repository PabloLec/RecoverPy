"""RecoverPy on the computer of the demo, which has disks of its own.

Only the list of disks is made up: no disk of the computer that records is
listed nor opened. The hard disk is a file holding a real filesystem, and
RecoverPy searches it, reads it and saves from it with its usual code.

Usage: computer.py DISK_FILE [ARGUMENT OF RECOVERPY...]
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import replace
from typing import NamedTuple

from recoverpy import bootstrap, cli
from recoverpy.lib.application.controller import Controller
from recoverpy.lib.export.service import ExportService
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.platforms.posix import PosixDestination
from recoverpy.lib.storage.contracts import OpenedTransport
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.models import (
    AccessState,
    DiscoveryReport,
    MountState,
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


SYSTEM, SEARCHED = "nvme0n1p2", "sda1"
DISKS = (
    Disk("nvme0n1", SourceKind.PHYSICAL_DISK, 477 * GIB),
    Disk("nvme0n1p1", SourceKind.PARTITION, GIB, "vfat", "/boot/efi"),
    Disk(SYSTEM, SourceKind.PARTITION, 476 * GIB, "ext4", "/"),
    Disk("sda", SourceKind.PHYSICAL_DISK, 1863 * GIB),
    Disk(SEARCHED, SourceKind.PARTITION, 1863 * GIB, "ext4", "/data"),
    Disk("sdb", SourceKind.PHYSICAL_DISK, 58 * GIB),
    Disk("sdb1", SourceKind.PARTITION, 58 * GIB, "exfat"),
)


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
        return replace(opened, kind=descriptor.kind)


class DemoTopology:
    """The home folder is on the SSD: saving there spares the hard disk."""

    def prove(
        self, source: tuple[int, ...], directory_fd: int, context: tuple[object, ...]
    ) -> Proof:
        def node(key: str, *parents: str) -> Node:
            return Node(key, parents, complete=True, terminal=not parents)

        graph = Graph(
            [node("nvme0n1"), node(SYSTEM, "nvme0n1"), node("sda"), node(SEARCHED, "sda")]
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
