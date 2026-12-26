"""The Win32 surface used by the Windows adapters, as a narrow protocol.

`Win32` (ctypes, loaded only on Windows) implements it; tests use fakes.
Every method raises `NativeError` (an OSError carrying `winerror`) captured
immediately after the failing call, or `ConfigError` for CONFIGRET codes,
which are a distinct domain. The closed list of control codes lives here:
no caller can issue an arbitrary IOCTL (§14.6).
"""

from __future__ import annotations

from typing import Protocol

GENERIC_READ = 0x80000000
FILE_READ_ATTRIBUTES = 0x80
QUERY_ONLY = 0
FILE_SHARE_READ = 1
FILE_SHARE_WRITE = 2
FILE_SHARE_DELETE = 4
SHARE_DEVICE = FILE_SHARE_READ | FILE_SHARE_WRITE
SHARE_ALL = SHARE_DEVICE | FILE_SHARE_DELETE
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
VOLUME_NAME_GUID = 1

IOCTL_DISK_GET_LENGTH_INFO = 0x0007405C
IOCTL_DISK_GET_DRIVE_LAYOUT_EX = 0x00070050
IOCTL_DISK_GET_DRIVE_GEOMETRY_EX = 0x000700A0
IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x002D1080
IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x00560000
FSCTL_ALLOW_EXTENDED_DASD_IO = 0x00090083
CONTROL_CODES = frozenset(
    {
        IOCTL_DISK_GET_LENGTH_INFO,
        IOCTL_DISK_GET_DRIVE_LAYOUT_EX,
        IOCTL_DISK_GET_DRIVE_GEOMETRY_EX,
        IOCTL_STORAGE_QUERY_PROPERTY,
        IOCTL_STORAGE_GET_DEVICE_NUMBER,
        IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS,
        FSCTL_ALLOW_EXTENDED_DASD_IO,
    }
)

# GetStorageDependencyInformation (virtdisk.h): HOST_VOLUMES asks where the
# object is stored, DISK_HANDLE says the handle is a disk.
STORAGE_DEPENDENCY_HOST_VOLUMES = 1
STORAGE_DEPENDENCY_DISK_HANDLE = 2
STORAGE_DEPENDENCY_VERSION = 2
STORAGE_DEPENDENCY_ROW = 64

# STORAGE_PROPERTY_QUERY (PropertyId, QueryType, AdditionalParameters[1]) = 12 bytes.
QUERY_DEVICE = (0).to_bytes(4, "little") + bytes(8)
QUERY_ALIGNMENT = (6).to_bytes(4, "little") + bytes(8)

ERROR_NO_MORE_FILES = 18
ERROR_MORE_DATA = 234
CR_BUFFER_SMALL = 0x1A


class NativeError(OSError):
    """A failed Win32 call: `winerror` is the code read right after it."""

    def __init__(self, code: int, operation: str, *, required: int | None = None) -> None:
        super().__init__(None, operation)
        self.winerror = code
        self.operation = operation
        self.required = required

    def __str__(self) -> str:
        return f"{self.operation}: win32 {self.winerror}"


class ConfigError(Exception):
    """A CONFIGRET failure (cfgmgr32); never mixed with GetLastError."""

    def __init__(self, code: int, operation: str) -> None:
        super().__init__(code, operation)
        self.code = code
        self.operation = operation


class Api(Protocol):
    def open(self, path: str, access: int, share: int, flags: int = 0) -> int: ...

    def close(self, handle: int) -> None: ...

    def ioctl(self, handle: int, code: int, request: bytes, capacity: int) -> bytes: ...

    def seek(self, handle: int, offset: int) -> int: ...

    def read(self, handle: int, address: int, length: int) -> int: ...

    def interface_list_size(self) -> int: ...

    def interface_list(self, capacity: int) -> bytes: ...

    def find_first_volume(self, capacity: int) -> tuple[int, bytes]: ...

    def find_next_volume(self, handle: int, capacity: int) -> bytes: ...

    def find_volume_close(self, handle: int) -> None: ...

    def volume_path_names(self, name: str, capacity: int) -> tuple[bytes, int]: ...

    def volume_information(self, root: str) -> tuple[str, str]: ...

    def final_path(self, handle: int, capacity: int, flags: int) -> tuple[bytes, int]: ...

    def file_id(self, handle: int) -> bytes: ...

    def storage_dependency(self, handle: int, capacity: int) -> tuple[bytes, int]: ...
