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
    is_collision,
    output_error,
    same_file,
    write_all,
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
        if not stat.S_ISDIR(os.fstat(parent).st_mode):
            return WriteReport(False, 0, None, output_error("not a directory"))
        if cancelled():
            return WriteReport(False, 0, None, StorageError(ErrorKind.CANCELLED, Stage.EXPORT))
        if not self._parent_current(parent, directory):
            return WriteReport(False, 0, None, output_error("directory changed"))
        refused = guard(parent)
        if refused is not None:
            return WriteReport(False, 0, None, refused)
        try:
            fd = os.open(name, WRITE_NEW_FLAGS, 0o600, dir_fd=parent)
        except OSError as failure:
            if is_collision(failure):
                return WriteReport(False, 0, None, collision=True)
            return WriteReport(False, 0, None, from_os_error(failure, Stage.EXPORT))
        written = 0
        error: StorageError | None = None
        created: os.stat_result | None = None
        try:
            created = os.fstat(fd)
            if not stat.S_ISREG(created.st_mode):
                error = output_error("output is not a regular file")
            elif not self._parent_current(parent, directory):
                error = output_error("directory changed")
            elif (refused := guard(parent)) is not None:
                error = refused
            else:
                written, error = write_all(fd, data, cancelled, self._write)
                if error is None:
                    self._sync(fd)
        except OSError as failure:
            error = error or from_os_error(failure, Stage.EXPORT)
        finally:
            try:
                self._close(fd)  # exactly once, never retried
            except OSError as failure:
                error = error or from_os_error(failure, Stage.EXPORT)
        path = None
        try:
            entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if (
                created is not None
                and same_file(entry, created)
                and self._parent_current(parent, directory)
            ):
                path = os.path.join(directory, name)
        except OSError:
            pass
        if path is None and error is None:
            error = output_error("output location not confirmed")
        return WriteReport(True, written, path, error)
