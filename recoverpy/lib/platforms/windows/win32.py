"""ctypes implementation of `windows.api.Api` (reference §8, §14.6, §16.2).

Loaded only on Windows (the DLLs are resolved in the constructor). Fixed
width types only (LLP64: no c_long), `argtypes`/`restype` on every function,
LARGE_INTEGER passed as c_int64, the last error read right after a failing
return and never after a success. Buffers are zero-copy ctypes arrays turned
into bytes only up to the count the API reported. Removable drives without
media must not raise an OS dialog: calls that may touch them run under
`SetThreadErrorMode(SEM_FAILCRITICALERRORS)`, restored afterwards.
"""

from __future__ import annotations

import ctypes as C
import sys
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any, cast

from recoverpy.lib.platforms.windows.api import (
    CONTROL_CODES,
    STORAGE_DEPENDENCY_DISK_HANDLE,
    STORAGE_DEPENDENCY_HOST_VOLUMES,
    STORAGE_DEPENDENCY_VERSION,
    ConfigError,
    NativeError,
)

D = C.c_uint32
B = C.c_int32
P = C.c_void_p
I64 = C.c_int64
INVALID_HANDLE_VALUE = C.c_void_p(-1).value
OPEN_EXISTING = 3
SEM_FAILCRITICALERRORS = 0x0001
LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x0800
ERROR_MOD_NOT_FOUND = 126
FILE_ID_INFO_CLASS = 18
GUID_DEVINTERFACE_DISK = uuid.UUID("53f56307-b6bf-11d0-94f2-00a0c91efb8b")
MAX_CAPACITY = 1 << 24


class GUID(C.Structure):
    _fields_ = (("data1", D), ("data2", C.c_uint16), ("data3", C.c_uint16), ("data4", C.c_uint8 * 8))


def _bind(library: Any, name: str, result: Any, *args: Any) -> Callable[..., Any]:
    function = getattr(library, name)
    function.restype = result
    function.argtypes = args
    return function


def _wide(capacity: int) -> C.Array[C.c_uint16]:
    if type(capacity) is not int or not 0 < capacity <= MAX_CAPACITY:
        raise ValueError("buffer capacity")
    buffer = (C.c_uint16 * capacity)()
    C.memset(C.addressof(buffer), 0xFF, 2 * capacity)
    return buffer


def _bytes(buffer: C.Array[Any]) -> bytes:
    return C.string_at(C.addressof(buffer), C.sizeof(buffer))


def _valid(handle: int | None) -> bool:
    return handle not in (None, 0, INVALID_HANDLE_VALUE)


class Win32:
    def __init__(self) -> None:
        if not sys.platform.startswith("win"):
            raise RuntimeError("Win32 API is only available on Windows")
        if C.sizeof(C.c_void_p) != 8 or C.sizeof(C.c_wchar) != 2:
            raise RuntimeError("unsupported Windows ABI")
        loader: Any = getattr(C, "WinDLL")  # noqa: B009 - absent from POSIX stubs
        kernel = loader("kernel32", use_last_error=True)
        config = loader("cfgmgr32")
        self._error: Callable[[], int] = getattr(C, "get_last_error")  # noqa: B009
        self._create = _bind(kernel, "CreateFileW", P, C.c_wchar_p, D, D, P, D, D, P)
        self._close = _bind(kernel, "CloseHandle", B, P)
        self._seek = _bind(kernel, "SetFilePointerEx", B, P, I64, C.POINTER(I64), D)
        self._read = _bind(kernel, "ReadFile", B, P, P, D, C.POINTER(D), P)
        self._ioctl = _bind(kernel, "DeviceIoControl", B, P, D, P, D, P, D, C.POINTER(D), P)
        self._first = _bind(kernel, "FindFirstVolumeW", P, P, D)
        self._next = _bind(kernel, "FindNextVolumeW", B, P, P, D)
        self._find_close = _bind(kernel, "FindVolumeClose", B, P)
        self._paths = _bind(kernel, "GetVolumePathNamesForVolumeNameW", B, C.c_wchar_p, P, D, C.POINTER(D))
        self._information = _bind(
            kernel,
            "GetVolumeInformationW",
            B,
            C.c_wchar_p,
            P,
            D,
            C.POINTER(D),
            C.POINTER(D),
            C.POINTER(D),
            P,
            D,
        )
        self._final = _bind(kernel, "GetFinalPathNameByHandleW", D, P, P, D, D)
        self._by_handle = _bind(kernel, "GetFileInformationByHandleEx", B, P, C.c_int32, P, D)
        self._error_mode = _bind(kernel, "SetThreadErrorMode", B, D, C.POINTER(D))
        self._list_size = _bind(
            config, "CM_Get_Device_Interface_List_SizeW", D, C.POINTER(D), C.POINTER(GUID), C.c_wchar_p, D
        )
        self._list = _bind(
            config, "CM_Get_Device_Interface_ListW", D, C.POINTER(GUID), C.c_wchar_p, P, D, D
        )
        self._disk_class = GUID.from_buffer_copy(GUID_DEVINTERFACE_DISK.bytes_le)

    def _fail(self, operation: str) -> NativeError:
        return NativeError(self._error(), operation)

    @contextmanager
    def _quiet(self) -> Generator[None]:
        """No 'insert a disk' dialog for this thread; previous mode restored."""
        previous = D(0)
        changed = bool(self._error_mode(SEM_FAILCRITICALERRORS, C.byref(previous)))
        try:
            yield
        finally:
            if changed:
                self._error_mode(previous.value, None)

    # ----------------------------------------------------------------- handles
    def open(self, path: str, access: int, share: int, flags: int = 0) -> int:
        with self._quiet():
            handle = self._create(path, access, share, None, OPEN_EXISTING, flags, None)
            if not _valid(handle):
                raise self._fail("CreateFileW")
        return cast("int", handle)

    def close(self, handle: int) -> None:
        if not self._close(handle):
            raise self._fail("CloseHandle")

    def ioctl(self, handle: int, code: int, request: bytes, capacity: int) -> bytes:
        if code not in CONTROL_CODES:
            raise ValueError("control code outside the closed list")
        if not 0 <= capacity <= MAX_CAPACITY:
            raise ValueError("ioctl capacity")
        source = C.create_string_buffer(request, max(1, len(request)))
        target = C.create_string_buffer(max(1, capacity))
        returned = D(0)
        if not self._ioctl(
            handle,
            code,
            source if request else None,
            len(request),
            target if capacity else None,
            capacity,
            C.byref(returned),
            None,
        ):
            raise self._fail("DeviceIoControl")
        if returned.value > capacity:
            raise NativeError(0, "DeviceIoControl count")
        return target.raw[: returned.value]

    def seek(self, handle: int, offset: int) -> int:
        actual = I64(-1)
        if not self._seek(handle, offset, C.byref(actual), 0):
            raise self._fail("SetFilePointerEx")
        return actual.value

    def read(self, handle: int, address: int, length: int) -> int:
        got = D(0)
        if not self._read(handle, address, length, C.byref(got), None):
            raise self._fail("ReadFile")
        return got.value

    # ------------------------------------------------------------- inventory
    def interface_list_size(self) -> int:
        count = D(0)
        code = self._list_size(C.byref(count), C.byref(self._disk_class), None, 0)
        if code != 0:
            raise ConfigError(code, "CM_Get_Device_Interface_List_SizeW")
        return count.value

    def interface_list(self, capacity: int) -> bytes:
        buffer = _wide(capacity)
        code = self._list(C.byref(self._disk_class), None, buffer, capacity, 0)
        if code != 0:
            raise ConfigError(code, "CM_Get_Device_Interface_ListW")
        return _bytes(buffer)

    def find_first_volume(self, capacity: int) -> tuple[int, bytes]:
        buffer = _wide(capacity)
        handle = self._first(buffer, capacity)
        if not _valid(handle):
            raise self._fail("FindFirstVolumeW")
        return cast("int", handle), _bytes(buffer)

    def find_next_volume(self, handle: int, capacity: int) -> bytes:
        buffer = _wide(capacity)
        if not self._next(handle, buffer, capacity):
            raise self._fail("FindNextVolumeW")
        return _bytes(buffer)

    def find_volume_close(self, handle: int) -> None:
        if not self._find_close(handle):
            raise self._fail("FindVolumeClose")

    def volume_path_names(self, name: str, capacity: int) -> tuple[bytes, int]:
        buffer = _wide(capacity)
        count = D(0)
        if not self._paths(name, buffer, capacity, C.byref(count)):
            error = self._error()
            raise NativeError(error, "GetVolumePathNamesForVolumeNameW", required=count.value)
        return _bytes(buffer), count.value

    def volume_information(self, root: str) -> tuple[str, str]:
        label = _wide(261)
        filesystem = _wide(261)
        with self._quiet():
            if not self._information(root, label, 261, None, None, None, filesystem, 261):
                raise self._fail("GetVolumeInformationW")
        return C.wstring_at(C.addressof(label)), C.wstring_at(C.addressof(filesystem))

    def final_path(self, handle: int, capacity: int, flags: int) -> tuple[bytes, int]:
        buffer = _wide(capacity)
        written = self._final(handle, buffer, capacity, flags)
        if written == 0:
            raise self._fail("GetFinalPathNameByHandleW")
        return _bytes(buffer), written

    def file_id(self, handle: int) -> bytes:
        buffer = C.create_string_buffer(24)
        if not self._by_handle(handle, FILE_ID_INFO_CLASS, buffer, 24):
            raise self._fail("GetFileInformationByHandleEx")
        return buffer.raw

    def storage_dependency(self, handle: int, capacity: int) -> tuple[bytes, int]:
        """STORAGE_DEPENDENCY_INFO of the disk `handle`, and the address it
        was at: its strings are absolute addresses inside the reply."""
        if not 8 <= capacity <= MAX_CAPACITY:
            raise ValueError("dependency capacity")
        # Loaded on demand: the only DLL that an edition of Windows may lack.
        loader: Any = getattr(C, "WinDLL")  # noqa: B009 - absent from POSIX stubs
        try:
            library = loader("virtdisk.dll", winmode=LOAD_LIBRARY_SEARCH_SYSTEM32)
        except OSError:
            raise NativeError(ERROR_MOD_NOT_FOUND, "virtdisk.dll") from None
        information = _bind(library, "GetStorageDependencyInformation", D, P, D, D, P, C.POINTER(D))
        buffer = (C.c_uint64 * ((capacity + 7) // 8))()  # aligned
        D.from_buffer(buffer).value = STORAGE_DEPENDENCY_VERSION
        used = D(0)
        flags = STORAGE_DEPENDENCY_HOST_VOLUMES | STORAGE_DEPENDENCY_DISK_HANDLE
        # The status is the return value itself, not the last error.
        status = information(handle, flags, capacity, buffer, C.byref(used))
        if status != 0:
            raise NativeError(status, "GetStorageDependencyInformation")
        if used.value > capacity:
            raise NativeError(0, "GetStorageDependencyInformation count")
        return _bytes(buffer)[: used.value], C.addressof(buffer)
