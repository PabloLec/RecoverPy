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
    Filled,
    created_report,
    fill_created,
    not_created,
    output_error,
    same_file,
)
from recoverpy.lib.platforms.windows.api import (
    FILE_FLAG_BACKUP_SEMANTICS,
    FILE_READ_ATTRIBUTES,
    SHARE_ALL,
    Api,
    NativeError,
)
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError, from_os_error


def is_device_namespace(directory: str) -> bool:
    lowered = directory.lower().replace("/", "\\")
    return lowered.startswith(("\\\\.\\", "\\\\?\\globalroot"))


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
        if is_device_namespace(directory):  # refused before any access
            return WriteReport(False, 0, None, output_error("device namespace"))
        try:
            before = os.stat(directory)
        except OSError as failure:
            return WriteReport(False, 0, None, from_os_error(failure, Stage.EXPORT))
        refusal = self._refusal_before_create(before, cancelled, guard, pinned)
        if refusal is not None:
            return WriteReport(False, 0, None, refusal)
        path = os.path.join(directory, name)
        try:
            fd = os.open(path, WRITE_NEW_FLAGS, 0o600)
        except OSError as failure:
            return not_created(failure)
        filled = fill_created(
            fd, data, cancelled,
            may_write=lambda: guard(self._file_handle(fd, pinned)),
            write=self._write, sync=self._sync, close=self._close,
        )
        return created_report(filled, self._confirmed_path(directory, before, path, filled))

    @staticmethod
    def _refusal_before_create(
        before: os.stat_result, cancelled: Callable[[], bool], guard: Guard, pinned: int | None
    ) -> StorageError | None:
        if not stat.S_ISDIR(before.st_mode):
            return output_error("not a directory")
        if cancelled():
            return StorageError(ErrorKind.CANCELLED, Stage.EXPORT)
        return guard(pinned)

    @staticmethod
    def _confirmed_path(
        directory: str, before: os.stat_result, path: str, filled: Filled
    ) -> str | None:
        """`path`, if the directory is the one checked and still holds the
        created file under that name."""
        if filled.identity is None:
            return None
        try:
            directory_now = os.stat(directory)
            entry = os.stat(path, follow_symlinks=False)
        except OSError:
            return None
        if same_file(directory_now, before) and same_file(entry, filled.identity):
            return path
        return None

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
