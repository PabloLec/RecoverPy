"""A Windows pseudo console (ConPTY) through ctypes, for the terminal smoke.

The command runs attached to a pseudo console fed by two pipes: what the
test writes to the input pipe arrives as keyboard input (VT sequences are
translated to console input events), and the console renders the screen as
VT sequences into the output pipe, which a thread drains continuously.
"""

from __future__ import annotations

import ctypes
import subprocess
import threading
from collections.abc import Sequence
from ctypes import wintypes

from terminals import Terminal, TerminalError

EXTENDED_STARTUPINFO_PRESENT = 0x00080000
STARTF_USESTDHANDLES = 0x00000100
PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
INFINITE = 0xFFFFFFFF
STILL_ACTIVE = 259

HANDLE = wintypes.HANDLE
BOOL = wintypes.BOOL
DWORD = wintypes.DWORD
POINTER = ctypes.POINTER
SIZE_T = ctypes.c_size_t
HRESULT = ctypes.c_long



class COORD(ctypes.Structure):
    _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE),
    ]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD),
    ]


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
PROTOTYPES = {
    "CreatePipe": (BOOL, [POINTER(HANDLE), POINTER(HANDLE), ctypes.c_void_p, DWORD]),
    "CreatePseudoConsole": (HRESULT, [COORD, HANDLE, HANDLE, DWORD, POINTER(HANDLE)]),
    "ClosePseudoConsole": (None, [HANDLE]),
    "ResizePseudoConsole": (HRESULT, [HANDLE, COORD]),
    "InitializeProcThreadAttributeList": (BOOL, [ctypes.c_void_p, DWORD, DWORD, POINTER(SIZE_T)]),
    "UpdateProcThreadAttribute": (BOOL, [
        ctypes.c_void_p, DWORD, SIZE_T, ctypes.c_void_p, SIZE_T, ctypes.c_void_p, ctypes.c_void_p,
    ]),
    "DeleteProcThreadAttributeList": (None, [ctypes.c_void_p]),
    "CreateProcessW": (BOOL, [
        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, BOOL, DWORD,
        ctypes.c_void_p, wintypes.LPCWSTR, POINTER(STARTUPINFOW), POINTER(PROCESS_INFORMATION),
    ]),
    "ReadFile": (BOOL, [HANDLE, ctypes.c_void_p, DWORD, POINTER(DWORD), ctypes.c_void_p]),
    "WriteFile": (BOOL, [HANDLE, ctypes.c_char_p, DWORD, POINTER(DWORD), ctypes.c_void_p]),
    "GetExitCodeProcess": (BOOL, [HANDLE, POINTER(DWORD)]),
    "TerminateProcess": (BOOL, [HANDLE, ctypes.c_uint]),
    "CloseHandle": (BOOL, [HANDLE]),
}
for _name, (_result, _arguments) in PROTOTYPES.items():
    _function = getattr(kernel32, _name)
    _function.restype = _result
    _function.argtypes = _arguments


def succeeded(ok: int, call: str) -> None:
    if not ok:
        raise TerminalError(f"{call} failed: error {ctypes.get_last_error()}")


def pipe() -> tuple[HANDLE, HANDLE]:
    read, write = HANDLE(), HANDLE()
    succeeded(kernel32.CreatePipe(ctypes.byref(read), ctypes.byref(write), None, 0), "CreatePipe")
    return read, write


class ConPtyTerminal(Terminal):
    def __init__(self, argv: Sequence[str], size: tuple[int, int]) -> None:
        super().__init__()
        keyboard_read, self._keyboard = pipe()
        self._screen, screen_write = pipe()
        self._console = HANDLE()
        columns, rows = size
        result = kernel32.CreatePseudoConsole(
            COORD(columns, rows), keyboard_read, screen_write, 0, ctypes.byref(self._console)
        )
        if result < 0:
            raise TerminalError(f"CreatePseudoConsole failed: 0x{result & 0xFFFFFFFF:08x}")
        # The pseudo console holds its own copies of these two ends.
        kernel32.CloseHandle(keyboard_read)
        kernel32.CloseHandle(screen_write)
        self._process = self._spawn(subprocess.list2cmdline(list(argv)))
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _spawn(self, command_line: str) -> PROCESS_INFORMATION:
        size = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        self._attributes = ctypes.create_string_buffer(size.value)
        succeeded(kernel32.InitializeProcThreadAttributeList(
            self._attributes, 1, 0, ctypes.byref(size)), "InitializeProcThreadAttributeList")
        succeeded(kernel32.UpdateProcThreadAttribute(
            self._attributes, 0, PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
            self._console, ctypes.sizeof(self._console), None, None,
        ), "UpdateProcThreadAttribute")
        startup = STARTUPINFOEXW()
        startup.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        # Null standard handles: the child gets the pseudo console's own,
        # instead of inheriting this process's (pipes on a CI runner).
        startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES
        startup.lpAttributeList = ctypes.cast(self._attributes, ctypes.c_void_p)
        process = PROCESS_INFORMATION()
        buffer = ctypes.create_unicode_buffer(command_line)
        succeeded(kernel32.CreateProcessW(
            None, buffer, None, None, False, EXTENDED_STARTUPINFO_PRESENT, None, None,
            ctypes.byref(startup.StartupInfo), ctypes.byref(process),
        ), "CreateProcessW")
        kernel32.CloseHandle(process.hThread)
        return process

    def _read(self) -> None:
        buffer = ctypes.create_string_buffer(65536)
        count = DWORD()
        while kernel32.ReadFile(self._screen, buffer, len(buffer), ctypes.byref(count), None):
            if not count.value:
                return
            self._received(buffer.raw[: count.value])

    def write(self, data: bytes) -> None:
        written = DWORD()
        succeeded(kernel32.WriteFile(self._keyboard, data, len(data), ctypes.byref(written), None),
                "WriteFile")

    def resize(self, size: tuple[int, int]) -> None:
        columns, rows = size
        result = kernel32.ResizePseudoConsole(self._console, COORD(columns, rows))
        if result < 0:
            raise TerminalError(f"ResizePseudoConsole failed: 0x{result & 0xFFFFFFFF:08x}")

    def exit_code(self) -> int | None:
        code = DWORD()
        succeeded(kernel32.GetExitCodeProcess(self._process.hProcess, ctypes.byref(code)),
                "GetExitCodeProcess")
        return None if code.value == STILL_ACTIVE else code.value

    def kill(self) -> None:
        kernel32.TerminateProcess(self._process.hProcess, 1)

    def close(self) -> None:
        kernel32.ClosePseudoConsole(self._console)  # ends the output pipe
        self._reader.join(5)
        kernel32.CloseHandle(self._keyboard)
        kernel32.CloseHandle(self._screen)
        kernel32.CloseHandle(self._process.hProcess)
        kernel32.DeleteProcThreadAttributeList(self._attributes)
