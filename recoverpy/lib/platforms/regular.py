"""Ordinary file access shared by every platform (reference §21.2, §22.2, §25.5).

Opening checks the type before `open` (a FIFO would block, a device or a
directory is not an image), then revalidates the opened handle itself: the
file read is the one that was checked, even if the path is replaced later.
The descriptor is read-only and binary (`O_BINARY` on Windows: no CRLF or
Ctrl-Z translation). Reads use `os.pread` when available, otherwise one lock
covers each `lseek` + `read` pair on the single session handle.
"""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Callable
from threading import Lock

from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError, from_os_error
from recoverpy.lib.storage.models import Observation

_OPEN_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_NOCTTY", 0)
    # Never block on a FIFO swapped in between the check and the open.
    | getattr(os, "O_NONBLOCK", 0)
)


def _unsupported(detail: str) -> StorageError:
    return StorageError(ErrorKind.UNSUPPORTED_SOURCE, Stage.OPEN, detail=detail)


def open_regular_file(path: str) -> int:
    """Open an existing ordinary file read-only and return the owned fd.

    Symbolic links are followed explicitly; the target must be an ordinary
    file and the opened handle must be that same file.
    """
    try:
        before = os.stat(path)
    except OSError as error:
        raise from_os_error(error, Stage.OPEN) from None
    if stat.S_ISDIR(before.st_mode):
        raise _unsupported("directory")
    if not stat.S_ISREG(before.st_mode):
        raise _unsupported("not an ordinary file")
    try:
        fd = os.open(path, _OPEN_FLAGS)
    except OSError as error:
        raise from_os_error(error, Stage.OPEN) from None
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            raise _unsupported("not an ordinary file")
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise StorageError(ErrorKind.SOURCE_CHANGED, Stage.OPEN, detail="replaced")
    except OSError as error:
        os.close(fd)
        raise from_os_error(error, Stage.OPEN) from None
    except BaseException:
        os.close(fd)
        raise
    return fd


def observe_regular_fd(fd: int) -> Observation:
    """Identity and version evidence of an opened ordinary file."""
    try:
        status = os.fstat(fd)
    except OSError as error:
        raise from_os_error(error, Stage.IDENTITY) from None
    if not stat.S_ISREG(status.st_mode):
        raise StorageError(ErrorKind.SOURCE_CHANGED, Stage.IDENTITY, detail="type")
    # Size and modification time. The POSIX change time is not compared: a
    # rename of the image (content untouched) updates it (reference §25.3).
    return Observation(
        identity=(status.st_dev, status.st_ino),
        version=(status.st_size, status.st_mtime_ns),
    )


class RegularFileTransport:
    """Owns one read-only fd of an ordinary file; closes it exactly once."""

    def __init__(self, fd: int, *, force_seek: bool = False) -> None:
        self._fd = fd
        self._lock = Lock()
        self._closed = False
        self._pread = None if force_seek else getattr(os, "pread", None)

    def read_native(self, offset: int, length: int) -> bytes:
        try:
            if self._pread is not None:
                return self._pread(self._fd, length, offset)
            with self._lock:
                if os.lseek(self._fd, offset, os.SEEK_SET) != offset:
                    raise StorageError(
                        ErrorKind.READ_ERROR, Stage.READ, offset=offset, detail="seek"
                    )
                return os.read(self._fd, length)
        except OSError as error:
            raise from_os_error(error, Stage.READ, offset=offset, length=length) from None

    def observe(self) -> Observation:
        return observe_regular_fd(self._fd)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            os.close(self._fd)
        except OSError as error:
            raise from_os_error(error, Stage.CLOSE) from None


# ---------------------------------------------------------------- output files
WRITE_CHUNK = 1 << 20
WRITE_NEW_FLAGS = (
    os.O_WRONLY
    | os.O_CREAT
    | os.O_EXCL
    | getattr(os, "O_BINARY", 0)
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_NOINHERIT", 0)
    | getattr(os, "O_NOFOLLOW", 0)
)


def same_file(a: os.stat_result, b: os.stat_result) -> bool:
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def output_error(detail: str) -> StorageError:
    return StorageError(ErrorKind.OUTPUT_ERROR, Stage.EXPORT, detail=detail)


def is_collision(error: OSError) -> bool:
    return error.errno == errno.EEXIST or getattr(error, "winerror", None) in (80, 183)


def write_all(
    fd: int,
    data: bytes,
    cancelled: Callable[[], bool],
    write: Callable[[int, memoryview], int],
) -> tuple[int, StorageError | None]:
    view = memoryview(data)
    written = 0
    while written < len(data):
        if cancelled():
            return written, StorageError(ErrorKind.CANCELLED, Stage.EXPORT)
        size = min(WRITE_CHUNK, len(data) - written)
        try:
            count = write(fd, view[written : written + size])
        except OSError as failure:
            return written, from_os_error(failure, Stage.EXPORT)
        if type(count) is not int or not 0 < count <= size:
            return written, output_error("invalid write count")
        written += count
    return written, None
