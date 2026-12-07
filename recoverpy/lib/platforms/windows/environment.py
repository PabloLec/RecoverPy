"""Windows environment advice: token elevation (UX hint only, §8, [W09]).

Never an access gate and never a UAC prompt: whether a device opens is
decided by the open itself. Any failure reports an unknown state.
"""

from __future__ import annotations

import ctypes as C
import sys
from typing import Any

TOKEN_QUERY = 0x0008
TOKEN_ELEVATION_CLASS = 20


def is_elevated() -> bool | None:
    if not sys.platform.startswith("win"):
        return None
    try:
        loader: Any = getattr(C, "WinDLL")  # noqa: B009 - absent from POSIX stubs
        kernel = loader("kernel32", use_last_error=True)
        advapi = loader("advapi32", use_last_error=True)
        current = kernel.GetCurrentProcess
        current.restype = C.c_void_p
        current.argtypes = ()
        open_token = advapi.OpenProcessToken
        open_token.restype = C.c_int32
        open_token.argtypes = (C.c_void_p, C.c_uint32, C.POINTER(C.c_void_p))
        information = advapi.GetTokenInformation
        information.restype = C.c_int32
        information.argtypes = (C.c_void_p, C.c_int32, C.c_void_p, C.c_uint32, C.POINTER(C.c_uint32))
        close = kernel.CloseHandle
        close.restype = C.c_int32
        close.argtypes = (C.c_void_p,)
        token = C.c_void_p()
        if not open_token(current(), TOKEN_QUERY, C.byref(token)):
            return None
        try:
            elevation = C.c_uint32(0)
            returned = C.c_uint32(0)
            if not information(
                token, TOKEN_ELEVATION_CLASS, C.byref(elevation), 4, C.byref(returned)
            ):
                return None
            if returned.value != 4:
                return None
            return elevation.value != 0
        finally:
            close(token)
    except (OSError, AttributeError):
        return None
