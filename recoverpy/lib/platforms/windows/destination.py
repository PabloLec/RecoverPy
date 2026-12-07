"""Windows regular-file destination (reference §15.7, §21.3).

Path-based exclusive create (O_BINARY, no handle inheritance): Python has no
portable dir_fd on Windows, so the parent identity is compared before and
after creation. Device namespaces are refused. A failed output is never
deleted.

With the Win32 API, the directory is pinned by a handle (backup semantics,
attributes only, every share mode) for the whole attempt. The storage guard
receives that handle before the exclusive create, then the handle of the
created file itself before the first byte: a rename racing the create
cannot move the write onto a volume that was not proven.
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
from recoverpy.lib.platforms.windows.api import (
    FILE_FLAG_BACKUP_SEMANTICS,
    FILE_READ_ATTRIBUTES,
    SHARE_ALL,
    Api,
    NativeError,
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
        api: Api | None = None,
        os_handle: Callable[[int], int] | None = None,
    ) -> None:
        self._write = write
        self._sync = sync
        self._close = close
        self._api = api
        self._os_handle = os_handle

    def write_new(
        self,
        directory: str,
        name: str,
        data: bytes,
        cancelled: Callable[[], bool],
        guard: Guard = no_guard,
    ) -> WriteReport:
        api = self._api
        if api is None:
            return self._write_new(directory, name, data, cancelled, guard, None)
        try:
            pinned = api.open(directory, FILE_READ_ATTRIBUTES, SHARE_ALL, FILE_FLAG_BACKUP_SEMANTICS)
        except NativeError as failure:
            return WriteReport(False, 0, None, from_os_error(failure, Stage.EXPORT))
        try:
            return self._write_new(directory, name, data, cancelled, guard, pinned)
        finally:
            try:
                api.close(pinned)
            except NativeError:
                pass  # the attributes-only handle never carried data

    def _write_new(
        self,
        directory: str,
        name: str,
        data: bytes,
        cancelled: Callable[[], bool],
        guard: Guard,
        pinned: int | None,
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
        refused = guard(pinned)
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
            elif (refused := guard(self._file_handle(fd, pinned))) is not None:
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

    def _file_handle(self, fd: int, pinned: int | None) -> int | None:
        """OS handle of the created file (borrowed, not closed here)."""
        if pinned is None:
            return None
        os_handle = self._os_handle
        if os_handle is None:
            import msvcrt  # only reached with the Win32 API, hence on Windows

            os_handle = getattr(msvcrt, "get_osfhandle")  # noqa: B009 - Windows-only stub
        try:
            return os_handle(fd)
        except OSError:
            return None
