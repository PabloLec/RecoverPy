"""Disk image backend, common to every platform (reference §1.1, §3.2).

An image is an ordinary file read byte for byte (`.img`, `.dd`, `.raw` or any
other name: nothing is inferred from the extension). It needs no privilege,
no mount and no raw inventory. Structured containers (VHDX, VMDK, QCOW2,
compressed DMG, E01) are not unpacked: they are scanned as plain bytes.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from itertools import count

from recoverpy.lib.platforms.regular import (
    RegularFileTransport,
    observe_regular_fd,
    open_regular_file,
)
from recoverpy.lib.storage.contracts import OpenedTransport
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.geometry import View
from recoverpy.lib.storage.models import (
    DEFAULT_IMAGE_BLOCK_SIZE,
    DiscoveryReport,
    SourceDescriptor,
    SourceKind,
)

BACKEND_NAME = "image"
_WINDOWS_DEVICE_PREFIXES = ("\\\\.\\", "//./", "\\\\?\\globalroot", "//?/globalroot")


def _is_windows_device_path(path: str) -> bool:
    return path.lower().startswith(_WINDOWS_DEVICE_PREFIXES)


class ImageBackend:
    """Opens user-designated image files; discovers nothing by itself."""

    name = BACKEND_NAME

    def __init__(
        self,
        *,
        open_file: Callable[[str], int] = open_regular_file,
        block_size: int = DEFAULT_IMAGE_BLOCK_SIZE,
        force_seek: bool = False,
    ) -> None:
        self._open_file = open_file
        self._block_size = block_size
        self._force_seek = force_seek
        self._ordinals = count(1)

    def describe(self, path: str, generation: int) -> SourceDescriptor:
        """Descriptor for a path typed or picked by the user (no I/O)."""
        locator = os.path.abspath(os.path.expanduser(path))
        return SourceDescriptor(
            source_id=f"image-{generation}-{next(self._ordinals)}",
            generation=generation,
            kind=SourceKind.IMAGE,
            backend=BACKEND_NAME,
            locator=locator,
            label=os.path.basename(locator) or locator,
        )

    def discover(self, generation: int) -> DiscoveryReport:
        return DiscoveryReport(generation, ())

    def open(self, descriptor: SourceDescriptor) -> OpenedTransport:
        if descriptor.backend != BACKEND_NAME or descriptor.kind is not SourceKind.IMAGE:
            raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail="not an image")
        if os.name == "nt" and _is_windows_device_path(descriptor.locator):
            # Raw device namespaces are never opened by the image backend.
            raise StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail="device path")
        fd = self._open_file(descriptor.locator)
        transport = RegularFileTransport(fd, force_seek=self._force_seek)
        try:
            baseline = observe_regular_fd(fd)
            size = baseline.version[0]
            return OpenedTransport(
                transport=transport,
                kind=SourceKind.IMAGE,
                view=View(parent_size=size, base=0, size=size, alignment=1),
                display_block_size=self._block_size,
                baseline=baseline,
            )
        except BaseException:
            transport.close()
            raise
