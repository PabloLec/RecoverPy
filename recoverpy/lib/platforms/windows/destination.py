"""Windows regular-file destination (reference §15.7, §21.3).

Path-based exclusive create (O_BINARY, no handle inheritance): Python has no
portable dir_fd on Windows, so the parent identity is compared before and
after creation. A hostile concurrent rename can still win a race before the
create (documented limit; handle-level checks come with the native Windows
backend). Device namespaces are refused. A failed output is never deleted.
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


class WindowsDestination:
    """Path-based exclusive create (O_BINARY, no inheritance)."""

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
        lowered = directory.lower().replace("/", "\\")
        if lowered.startswith(("\\\\.\\", "\\\\?\\globalroot")):
            return WriteReport(False, 0, None, output_error("device namespace"))
        try:
            before = os.stat(directory)
        except OSError as failure:
            return WriteReport(False, 0, None, from_os_error(failure, Stage.EXPORT))
        if not stat.S_ISDIR(before.st_mode):
            return WriteReport(False, 0, None, output_error("not a directory"))
        if cancelled():
            return WriteReport(False, 0, None, StorageError(ErrorKind.CANCELLED, Stage.EXPORT))
        refused = guard(None)  # no pinned directory handle on this path yet
        if refused is not None:
            return WriteReport(False, 0, None, refused)
        path = os.path.join(directory, name)
        try:
            fd = os.open(path, WRITE_NEW_FLAGS, 0o600)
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
            elif (refused := guard(None)) is not None:
                error = refused
            else:
                written, error = write_all(fd, data, cancelled, self._write)
                if error is None:
                    self._sync(fd)
        except OSError as failure:
            error = error or from_os_error(failure, Stage.EXPORT)
        finally:
            try:
                self._close(fd)
            except OSError as failure:
                error = error or from_os_error(failure, Stage.EXPORT)
        confirmed: str | None = None
        try:
            if (
                created is not None
                and same_file(os.stat(directory), before)
                and same_file(os.stat(path, follow_symlinks=False), created)
            ):
                confirmed = path
        except OSError:
            pass
        if confirmed is None and error is None:
            error = output_error("output location not confirmed")
        return WriteReport(True, written, confirmed, error)
