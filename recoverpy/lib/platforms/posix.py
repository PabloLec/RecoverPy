"""Primitives shared by the Linux and Darwin adapters only.

`PosixDestination` pins the parent directory with an O_DIRECTORY descriptor
and creates the output relative to it (§15.7, §21.3): a renamed or replaced
parent never receives the payload. It creates exclusively, never follows a
final symlink, syncs and closes exactly once, and never deletes a failed
output.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable

from recoverpy.lib.export.contracts import (
    Guard,
    WriteReport,
    is_portable_basename,
    no_guard,
)
from recoverpy.lib.platforms.regular import (
    WRITE_NEW_FLAGS,
    Filled,
    created_report,
    fill_created,
    not_created,
    output_error,
    same_file,
)
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError, from_os_error


def effective_uid() -> int | None:
    """Effective user ID, or None when the platform does not expose one."""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return None
    return int(geteuid())


def is_effective_root() -> bool | None:
    uid = effective_uid()
    return None if uid is None else uid == 0


class PosixDestination:
    def __init__(
        self,
        *,
        write: Callable[[int, memoryview], int] = os.write,
        sync: Callable[[int], None] = os.fsync,
        close: Callable[[int], None] = os.close,
    ) -> None:
        self._write = write
        self._sync = sync
        self._close = close

    def write_new(
        self,
        directory: str,
        name: str,
        data: bytes,
        cancelled: Callable[[], bool],
        guard: Guard = no_guard,
    ) -> WriteReport:
        if not is_portable_basename(name):
            raise ValueError("invalid output name")
        # The folder may be reached through links (`~/Documents` moved elsewhere):
        # they are followed once, here. What they lead to is then pinned.
        directory = os.path.realpath(directory)
        flags = os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_DIRECTORY", 0)
        try:
            parent = os.open(directory, flags | getattr(os, "O_NOFOLLOW", 0))
        except OSError as failure:
            return WriteReport(False, 0, None, from_os_error(failure, Stage.EXPORT))
        try:
            return self._write_in(parent, directory, name, data, cancelled, guard)
        finally:
            os.close(parent)

    def _parent_current(self, parent: int, directory: str) -> bool:
        try:
            return same_file(os.fstat(parent), os.stat(directory, follow_symlinks=False))
        except OSError:
            return False

    def _write_in(
        self,
        parent: int,
        directory: str,
        name: str,
        data: bytes,
        cancelled: Callable[[], bool],
        guard: Guard,
    ) -> WriteReport:
        refusal = self._refusal_before_create(parent, directory, cancelled, guard)
        if refusal is not None:
            return WriteReport(False, 0, None, refusal)
        try:
            fd = os.open(name, WRITE_NEW_FLAGS, 0o600, dir_fd=parent)
        except OSError as failure:
            return not_created(failure)

        def may_write() -> StorageError | None:
            if not self._parent_current(parent, directory):
                return output_error("directory changed")
            return guard(parent)

        filled = fill_created(
            fd, data, cancelled,
            may_write=may_write, write=self._write, sync=self._sync, close=self._close,
        )
        return created_report(filled, self._confirmed_path(parent, directory, name, filled))

    def _refusal_before_create(
        self, parent: int, directory: str, cancelled: Callable[[], bool], guard: Guard
    ) -> StorageError | None:
        if not stat.S_ISDIR(os.fstat(parent).st_mode):
            return output_error("not a directory")
        if cancelled():
            return StorageError(ErrorKind.CANCELLED, Stage.EXPORT)
        if not self._parent_current(parent, directory):
            return output_error("directory changed")
        return guard(parent)

    def _confirmed_path(self, parent: int, directory: str, name: str, filled: Filled) -> str | None:
        """The output path, if it still names the created file in the
        directory that was checked."""
        if filled.identity is None:
            return None
        try:
            entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except OSError:
            return None
        if same_file(entry, filled.identity) and self._parent_current(parent, directory):
            return os.path.join(directory, name)
        return None
