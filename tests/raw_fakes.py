"""An ordinary file presented as a raw partition, and a scripted topology probe."""

from __future__ import annotations

import os
from dataclasses import replace

from recoverpy.lib.application.controller import Controller
from recoverpy.lib.application.models import SourcePhase
from recoverpy.lib.export.models import AddResult
from recoverpy.lib.export.service import ExportService
from recoverpy.lib.platforms.image import ImageBackend
from recoverpy.lib.platforms.posix import PosixDestination
from recoverpy.lib.platforms.windows.destination import WindowsDestination
from recoverpy.lib.storage.models import SourceKind
from recoverpy.lib.storage.service import StorageService
from recoverpy.lib.storage.topology import Proof
from tests.helpers_wait import wait_until


class RawImageBackend(ImageBackend):
    def open(self, descriptor):
        as_image = replace(descriptor, backend="image", kind=SourceKind.IMAGE)
        return replace(super().open(as_image), kind=SourceKind.PARTITION)


class FakeProbe:
    def __init__(self, relation):
        self.relation = relation
        self.calls = []

    def prove(self, source, directory_fd, context):
        self.calls.append((source, directory_fd))
        return Proof(self.relation, f"digest-{self.relation.value}")


def raw_controller(tmp_path, relation, data=b"secret data " * 100):
    """Controller with an opened raw-looking source and block 0 selected."""
    backend = RawImageBackend()
    probe = FakeProbe(relation)
    if os.name == "nt":
        from recoverpy.lib.platforms.windows.win32 import Win32

        destination = WindowsDestination(api=Win32())
    else:
        destination = PosixDestination()
    controller = Controller(
        StorageService({"raw": backend}), export=ExportService(destination), topology=probe
    )
    image = tmp_path / "part.img"
    image.write_bytes(data)
    descriptor = replace(backend.describe(str(image), 1), backend="raw", kind=SourceKind.PARTITION)
    assert controller.open_source(descriptor)
    wait_until(lambda: controller.poll().phase is SourcePhase.OPEN)
    controller.request_preview(0)
    wait_until(lambda: controller.poll().preview is not None)
    assert controller.add_preview_to_selection() is AddResult.ADDED
    return controller, probe
