"""Structured storage errors (reference §5.2, §24.2).

Errors carry a product category (`ErrorKind`), the stage where they happened
and the native domain/code when one exists. They never carry a path, the
searched text or recovered bytes: `str(error)` is safe to show and to log.

Native codes are classified by explicit (domain, code, stage) tuples, never by
matching localized messages, and errno and Win32 codes are never mixed up
(errno 5 is EIO, Win32 5 is ERROR_ACCESS_DENIED).
"""

from __future__ import annotations

import errno as _errno
from enum import Enum


class ErrorKind(Enum):
    ACCESS_DENIED = "access denied"
    NOT_FOUND = "not found"
    NO_MEDIA = "no media"
    DEVICE_CHANGED = "device changed"
    BUSY = "busy"
    UNSUPPORTED_SOURCE = "unsupported source"
    UNSUPPORTED_CAPABILITY = "unsupported capability"
    INVALID_REQUEST = "invalid request"
    OUT_OF_RANGE = "out of range"
    INVALID_GEOMETRY = "invalid geometry"
    SHORT_READ = "short read"
    READ_ERROR = "read error"
    READ_ERROR_LIMIT = "too many read errors"
    NATIVE_TIMEOUT = "native timeout"
    INTERRUPTED = "interrupted"
    CANCELLED = "cancelled"
    UNEXPECTED_ABORT = "unexpected abort"
    SESSION_CLOSED = "session closed"
    SOURCE_CHANGED = "source changed"
    SOURCE_REMOVED = "source removed"
    PROOF_LOST = "identity proof lost"
    OUTPUT_ERROR = "output error"
    SHARED_STORAGE = "shared storage"
    CONSENT_REQUIRED = "consent required"
    CLOSE_ERROR = "close error"
    NATIVE_ERROR = "native error"


class Stage(Enum):
    DISCOVER = "discover"
    OPEN = "open"
    OPTIONAL = "optional"
    IDENTITY = "identity"
    READ = "read"
    EXPORT = "export"
    CLOSE = "close"
    CANCEL = "cancel"


class Domain(Enum):
    ERRNO = "errno"
    WIN32 = "win32"


_USER_MESSAGES: dict[ErrorKind, str] = {
    ErrorKind.ACCESS_DENIED: (
        "Access denied. Reading a disk needs administrator rights: start RecoverPy "
        "with sudo, or as administrator on Windows."
    ),
    ErrorKind.NOT_FOUND: "The source does not exist (anymore).",
    ErrorKind.NO_MEDIA: "No media is present in this device.",
    ErrorKind.DEVICE_CHANGED: "The device changed or was disconnected.",
    ErrorKind.BUSY: "The source is busy or locked by another program.",
    ErrorKind.UNSUPPORTED_SOURCE: "This kind of source is not supported.",
    ErrorKind.UNSUPPORTED_CAPABILITY: "This operation is not supported by the source.",
    ErrorKind.INVALID_REQUEST: "The request was rejected by the system.",
    ErrorKind.OUT_OF_RANGE: "The requested range is outside the source.",
    ErrorKind.INVALID_GEOMETRY: "The source reports an unusable size or geometry.",
    ErrorKind.SHORT_READ: "The source returned less data than announced.",
    ErrorKind.READ_ERROR: "The source could not be read (I/O error).",
    ErrorKind.READ_ERROR_LIMIT: (
        "Too many unreadable ranges: the search stopped. This disk may be failing; "
        "make an image of it with a dedicated tool (such as GNU ddrescue) and search "
        "the image instead."
    ),
    ErrorKind.NATIVE_TIMEOUT: "The system reported a timeout while reading.",
    ErrorKind.INTERRUPTED: "The operation was interrupted.",
    ErrorKind.CANCELLED: "The operation was cancelled.",
    ErrorKind.UNEXPECTED_ABORT: "The system aborted the operation.",
    ErrorKind.SESSION_CLOSED: "The source is closed.",
    ErrorKind.SOURCE_CHANGED: "The source changed since it was opened.",
    ErrorKind.SOURCE_REMOVED: "The source was removed.",
    ErrorKind.PROOF_LOST: "The identity of the source can no longer be confirmed.",
    ErrorKind.OUTPUT_ERROR: "The output file could not be written.",
    ErrorKind.SHARED_STORAGE: (
        "This folder is on the same storage as the source being recovered: writing "
        "there could overwrite the data. Choose a folder on another disk."
    ),
    ErrorKind.CONSENT_REQUIRED: (
        "RecoverPy cannot prove that this folder is on another disk than the source."
    ),
    ErrorKind.CLOSE_ERROR: "The source could not be closed cleanly.",
    ErrorKind.NATIVE_ERROR: "The system reported an unexpected error.",
}

# Categories that end the session: the handle can no longer be trusted.
INVALIDATING_KINDS = frozenset(
    {
        ErrorKind.NO_MEDIA,
        ErrorKind.DEVICE_CHANGED,
        ErrorKind.SOURCE_CHANGED,
        ErrorKind.SOURCE_REMOVED,
        ErrorKind.PROOF_LOST,
    }
)


class StorageError(Exception):
    """Redacted, structured storage failure."""

    def __init__(
        self,
        kind: ErrorKind,
        stage: Stage,
        *,
        domain: Domain | None = None,
        code: int | None = None,
        offset: int | None = None,
        length: int | None = None,
        detail: str = "",
    ) -> None:
        # `detail` must be a constant diagnostic string, never user data.
        self.kind = kind
        self.stage = stage
        self.domain = domain
        self.code = code
        self.offset = offset
        self.length = length
        self.detail = detail
        super().__init__(self._describe())

    def _describe(self) -> str:
        parts = [f"{self.stage.value}: {self.kind.value}"]
        if self.domain is not None and self.code is not None:
            parts.append(f"{self.domain.value}={self.code}")
        if self.offset is not None:
            parts.append(f"offset={self.offset}")
        if self.length is not None:
            parts.append(f"length={self.length}")
        if self.detail:
            parts.append(self.detail)
        return " ".join(parts)

    @property
    def user_message(self) -> str:
        message = _USER_MESSAGES[self.kind]
        if self.kind is ErrorKind.OUTPUT_ERROR and self.code is not None:
            for domain, codes, reason in _OUTPUT_REASONS:
                if self.domain is domain and self.code in codes:
                    return f"{message} {reason}"
        return message

    @property
    def invalidates_session(self) -> bool:
        return self.kind in INVALIDATING_KINDS


def _errno_set(*names: str) -> frozenset[int]:
    return frozenset(getattr(_errno, name) for name in names if hasattr(_errno, name))


_DENIED = _errno_set("EACCES", "EPERM")
_MISSING = _errno_set("ENOENT", "ENOTDIR")
_NO_MEDIA = _errno_set("ENODEV", "ENXIO", "ENOMEDIUM")
_CHANGED = _errno_set("ESTALE", "EBADF")
_BUSY = _errno_set("EBUSY", "EAGAIN", "EWOULDBLOCK", "ETXTBSY")
_UNSUPPORTED = _errno_set("ENOTTY", "EOPNOTSUPP", "ENOSYS", "ENOTSUP")
_INVALID = _errno_set("EINVAL", "EOVERFLOW", "EFAULT", "EISDIR")
_TIMEOUT = _errno_set("ETIMEDOUT")

_WIN_DENIED = frozenset({5, 1314})
_WIN_MISSING = frozenset({2, 3})
_WIN_NO_MEDIA = frozenset({21, 1112})
_WIN_CHANGED = frozenset({6, 20, 107, 1110, 1111, 1167})
_WIN_BUSY = frozenset({32, 33, 170})
_WIN_UNSUPPORTED = frozenset({1, 50})
_WIN_INVALID = frozenset({24, 87, 122, 234})
_WIN_TIMEOUT = frozenset({121, 1460})
_WIN_READ = frozenset({23, 27, 30, 1117})

# What the user can do about a file that could not be written.
_FULL, _NOT_ALLOWED, _GONE, _READ_ONLY = (
    "The disk is full.",
    "You are not allowed to write in this folder.",
    "This folder does not exist (anymore).",
    "This disk is read-only.",
)
_OUTPUT_REASONS = (
    (Domain.ERRNO, _errno_set("ENOSPC", "EDQUOT"), _FULL),
    (Domain.ERRNO, _DENIED, _NOT_ALLOWED),
    (Domain.ERRNO, _MISSING, _GONE),
    (Domain.ERRNO, _errno_set("EROFS"), _READ_ONLY),
    (Domain.WIN32, frozenset({39, 112}), _FULL),
    (Domain.WIN32, _WIN_DENIED, _NOT_ALLOWED),
    (Domain.WIN32, _WIN_MISSING, _GONE),
    (Domain.WIN32, frozenset({19}), _READ_ONLY),
)


def classify(
    domain: Domain, code: int, stage: Stage, *, stop_requested: bool = False
) -> ErrorKind:
    """Map a native (domain, code) at `stage` to a product category."""
    if type(code) is not int:
        raise TypeError("native code must be an int")
    if stage is Stage.CLOSE:
        return ErrorKind.CLOSE_ERROR
    if stage is Stage.EXPORT:
        # The output is distinct from the source: even a CRC error is an output error.
        return ErrorKind.OUTPUT_ERROR
    unsupported = (
        ErrorKind.UNSUPPORTED_CAPABILITY
        if stage is Stage.OPTIONAL
        else ErrorKind.UNSUPPORTED_SOURCE
    )
    if domain is Domain.ERRNO:
        table: tuple[tuple[frozenset[int], ErrorKind], ...] = (
            (_DENIED, ErrorKind.ACCESS_DENIED),
            (_MISSING, ErrorKind.NOT_FOUND),
            (_NO_MEDIA, ErrorKind.NO_MEDIA),
            (_CHANGED, ErrorKind.DEVICE_CHANGED),
            (_BUSY, ErrorKind.BUSY),
            (_UNSUPPORTED, unsupported),
            (_INVALID, ErrorKind.INVALID_REQUEST),
            (_TIMEOUT, ErrorKind.NATIVE_TIMEOUT),
        )
        for codes, kind in table:
            if code in codes:
                return kind
        if code == _errno.EINTR:
            return ErrorKind.INTERRUPTED
        if code == _errno.EIO:
            return ErrorKind.READ_ERROR if stage is Stage.READ else ErrorKind.NATIVE_ERROR
        return ErrorKind.NATIVE_ERROR
    if code == 995:  # ERROR_OPERATION_ABORTED
        return ErrorKind.CANCELLED if stop_requested else ErrorKind.UNEXPECTED_ABORT
    table = (
        (_WIN_DENIED, ErrorKind.ACCESS_DENIED),
        (_WIN_MISSING, ErrorKind.NOT_FOUND),
        (_WIN_NO_MEDIA, ErrorKind.NO_MEDIA),
        (_WIN_CHANGED, ErrorKind.DEVICE_CHANGED),
        (_WIN_BUSY, ErrorKind.BUSY),
        (_WIN_UNSUPPORTED, unsupported),
        (_WIN_INVALID, ErrorKind.INVALID_REQUEST),
        (_WIN_TIMEOUT, ErrorKind.NATIVE_TIMEOUT),
    )
    for codes, kind in table:
        if code in codes:
            return kind
    if code == 38:  # ERROR_HANDLE_EOF inside the announced size
        return ErrorKind.SHORT_READ if stage is Stage.READ else ErrorKind.NATIVE_ERROR
    if code in _WIN_READ:
        return ErrorKind.READ_ERROR if stage is Stage.READ else ErrorKind.NATIVE_ERROR
    return ErrorKind.NATIVE_ERROR


def from_os_error(
    error: OSError, stage: Stage, *, offset: int | None = None, length: int | None = None
) -> StorageError:
    """Convert an OSError into a redacted StorageError (message dropped).

    On Windows an OSError may carry both `winerror` and `errno`: the Win32
    code is authoritative and the errno is never reinterpreted as Win32.
    """
    winerror = getattr(error, "winerror", None)
    if isinstance(winerror, int):
        domain, code = Domain.WIN32, winerror
    elif isinstance(error.errno, int):
        domain, code = Domain.ERRNO, error.errno
    else:
        return StorageError(ErrorKind.NATIVE_ERROR, stage, offset=offset, length=length)
    return StorageError(
        classify(domain, code, stage),
        stage,
        domain=domain,
        code=code,
        offset=offset,
        length=length,
    )
