"""ctypes implementation of `darwin.api.Native` (reference §9.2, §14.7, §18.2, §21.5).

Loaded only on macOS. Types follow the SDK headers on the 64-bit ABIs:
io_object_t / mach_port_t are 32-bit (never c_void_p), kern_return_t is
int32, CF references are pointers, CFIndex is a signed long, CF Boolean is
8-bit and boolean_t is 32-bit. Ownership: Create/Copy/IOIteratorNext/
GetMatchingService results are released exactly once in `finally`; Get
results are borrowed; IOServiceGetMatching* consume the matching dictionary
even on failure. No Disk Arbitration session, no run loop, no user client.
"""

from __future__ import annotations

import ctypes as C
import ctypes.util
import platform
import sys
from collections.abc import Callable
from typing import Any

from recoverpy.lib.platforms.darwin import wire
from recoverpy.lib.platforms.darwin.api import (
    MAX_ANCESTRY,
    Ancestry,
    Entry,
    Media,
    NativeError,
)
from recoverpy.lib.platforms.darwin.wire import Collection, Malformed, Mount, StatFS

_U32 = C.c_uint32
_I32 = C.c_int32
_PTR = C.c_void_p
CFINDEX = C.c_long  # CFIndex (signed long)
IO_OBJECT = _U32  # io_object_t (mach_port_t); both asserted by the ABI check
UTF8 = 0x08000100  # kCFStringEncodingUTF8
SINT64 = 4  # kCFNumberSInt64Type
MAIN_PORT = 0  # kIOMainPortDefault (MACH_PORT_NULL)
MNT_NOWAIT = 2
MAX_MOUNTS = 8192
SERVICE_PLANE = b"IOService"


class CFRange(C.Structure):
    _fields_ = [("location", CFINDEX), ("length", CFINDEX)]


def _library(name: str, *, errno: bool = False) -> C.CDLL:
    # The dyld shared cache may hide the file: never test the path on disk.
    path = ctypes.util.find_library(name) or f"/System/Library/Frameworks/{name}.framework/{name}"
    return C.CDLL(path, use_errno=errno)


def _bind(library: C.CDLL, name: str, restype: Any, *argtypes: Any) -> Callable[..., Any]:
    function = getattr(library, name)
    function.restype = restype
    function.argtypes = argtypes
    return function


def _inode64(name: str) -> str:
    # Intel processes (including Rosetta) need the 64-bit inode symbol; arm64
    # has a single ABI and no suffix. Never fall back to the legacy layout.
    return f"{name}$INODE64" if platform.machine() == "x86_64" else name


class DarwinNative:
    """Read-only IOKit / CoreFoundation / libSystem surface."""

    def __init__(self) -> None:
        if not sys.platform.startswith("darwin"):
            raise OSError("IOKit is only available on macOS")
        io = _library("IOKit")
        cf = _library("CoreFoundation")
        libc = C.CDLL(ctypes.util.find_library("System") or "/usr/lib/libSystem.B.dylib", use_errno=True)
        self._matching = _bind(io, "IOServiceMatching", _PTR, C.c_char_p)
        self._bsd_matching = _bind(io, "IOBSDNameMatching", _PTR, _U32, _U32, C.c_char_p)
        self._id_matching = _bind(io, "IORegistryEntryIDMatching", _PTR, C.c_uint64)
        self._services = _bind(io, "IOServiceGetMatchingServices", _I32, _U32, _PTR, C.POINTER(_U32))
        self._service = _bind(io, "IOServiceGetMatchingService", _U32, _U32, _PTR)
        self._next = _bind(io, "IOIteratorNext", _U32, _U32)
        self._valid = _bind(io, "IOIteratorIsValid", _U32, _U32)
        self._release = _bind(io, "IOObjectRelease", _I32, _U32)
        self._class = _bind(io, "IOObjectGetClass", _I32, _U32, C.c_char_p)
        self._conforms = _bind(io, "IOObjectConformsTo", _U32, _U32, C.c_char_p)
        self._entry_id = _bind(io, "IORegistryEntryGetRegistryEntryID", _I32, _U32, C.POINTER(C.c_uint64))
        self._parents = _bind(io, "IORegistryEntryGetParentIterator", _I32, _U32, C.c_char_p, C.POINTER(_U32))
        self._property = _bind(io, "IORegistryEntryCreateCFProperty", _PTR, _U32, _PTR, _PTR, _U32)
        self._string = _bind(cf, "CFStringCreateWithCString", _PTR, _PTR, C.c_char_p, _U32)
        self._cf_release = _bind(cf, "CFRelease", None, _PTR)
        self._type_of = _bind(cf, "CFGetTypeID", C.c_ulong, _PTR)
        self._string_type = _bind(cf, "CFStringGetTypeID", C.c_ulong)()
        self._number_type = _bind(cf, "CFNumberGetTypeID", C.c_ulong)()
        self._boolean_type = _bind(cf, "CFBooleanGetTypeID", C.c_ulong)()
        self._length = _bind(cf, "CFStringGetLength", CFINDEX, _PTR)
        self._max_size = _bind(cf, "CFStringGetMaximumSizeForEncoding", CFINDEX, CFINDEX, _U32)
        self._get_bytes = _bind(
            cf,
            "CFStringGetBytes",
            CFINDEX,
            _PTR,
            CFRange,
            _U32,
            C.c_uint8,
            C.c_uint8,
            _PTR,
            CFINDEX,
            C.POINTER(CFINDEX),
        )
        self._number = _bind(cf, "CFNumberGetValue", C.c_uint8, _PTR, CFINDEX, _PTR)
        self._is_float = _bind(cf, "CFNumberIsFloatType", C.c_uint8, _PTR)
        self._boolean = _bind(cf, "CFBooleanGetValue", C.c_uint8, _PTR)
        self._getfsstat = _bind(libc, _inode64("getfsstat"), C.c_int, _PTR, C.c_int, C.c_int)
        self._fstatfs = _bind(libc, _inode64("fstatfs"), C.c_int, C.c_int, C.POINTER(StatFS))

    # ------------------------------------------------------------ ownership
    def _free(self, obj: int) -> None:
        code = self._release(obj)
        if code:
            raise NativeError(code, "IOObjectRelease")

    def _iterator(self, matching: int | None) -> int:
        if not matching:
            raise NativeError(0, "matching dictionary")
        iterator = _U32(0)
        code = self._services(MAIN_PORT, matching, C.byref(iterator))  # consumes matching
        if code or not iterator.value:
            raise NativeError(code, "IOServiceGetMatchingServices")
        return iterator.value

    def _one(self, matching: int | None) -> int:
        if not matching:
            raise NativeError(0, "matching dictionary")
        return int(self._service(MAIN_PORT, matching))  # consumes matching; 0 = none

    # ----------------------------------------------------------- properties
    def _read(self, obj: int, key: str, kind: str) -> object:
        name = self._string(None, key.encode("ascii"), UTF8)
        if not name:
            raise NativeError(0, "CFStringCreateWithCString")
        try:
            value = self._property(obj, name, None, 0)
        finally:
            self._cf_release(name)
        if not value:
            return None
        try:
            kind_id = self._type_of(value)
            if kind == "bool":
                wire.need(kind_id == self._boolean_type, "boolean type")
                return bool(self._boolean(value))
            if kind == "number":
                wire.need(kind_id == self._number_type and not self._is_float(value), "number type")
                number = C.c_int64(0)
                wire.need(bool(self._number(value, SINT64, C.byref(number))), "number range")
                wire.need(number.value >= 0, "negative number")
                return number.value
            wire.need(kind_id == self._string_type, "string type")
            return self._text(value, kind)
        finally:
            self._cf_release(value)

    def _text(self, value: int, kind: str) -> str:
        bsd = kind == "bsd"
        units = int(self._length(value))
        limit = wire.MAX_BSD_UNITS if bsd else wire.MAX_TEXT_UNITS
        wire.need(0 <= units <= limit, "string length")
        capacity = int(self._max_size(units, UTF8))
        wire.need(units <= capacity <= (wire.MAX_BSD_BYTES if bsd else wire.MAX_TEXT_BYTES), "string capacity")
        buffer = C.create_string_buffer(max(capacity, 1))
        used = CFINDEX(-1)
        converted = int(
            self._get_bytes(value, CFRange(0, units), UTF8, 0, 0, buffer, capacity, C.byref(used))
        )
        payload = buffer.raw[:capacity]
        if bsd:
            return wire.decode_bsd(payload, units, converted, used.value)
        return wire.decode_text(payload, units, converted, used.value)

    def _optional(self, obj: int, key: str, kind: str) -> Any:
        try:
            return self._read(obj, key, kind)
        except Malformed:
            return None  # an unreadable optional field is unknown, never a default

    def _registry_id(self, obj: int) -> int:
        value = C.c_uint64(0)
        code = self._entry_id(obj, C.byref(value))
        if code:
            raise NativeError(code, "IORegistryEntryGetRegistryEntryID")
        return value.value

    def _describe(self, obj: int) -> Media | None:
        bsd = self._read(obj, "BSD Name", "bsd")
        if bsd is None:
            return None  # not published as a BSD node (yet): never invent one
        try:
            registry_id = self._registry_id(obj)
        except NativeError as failure:
            raise Malformed("registry id") from failure
        return Media(
            registry_id=registry_id,
            bsd=str(bsd),
            size=self._optional(obj, "Size", "number"),
            block=self._optional(obj, "Preferred Block Size", "number"),
            whole=self._optional(obj, "Whole", "bool"),
            leaf=self._optional(obj, "Leaf", "bool"),
            writable=self._optional(obj, "Writable", "bool"),
            removable=self._optional(obj, "Removable", "bool"),
            content=self._optional(obj, "Content", "text"),
        )

    # ----------------------------------------------------------------- Native
    def media(self) -> Collection[Media]:
        found = wire.collect(
            lambda: self._iterator(self._matching(b"IOMedia")),
            lambda it: int(self._next(it)) or None,
            lambda it: bool(self._valid(it)),
            self._describe,
            self._free,
        )
        names = [row.bsd for row in found.rows]
        duplicated = {name for name in names if names.count(name) > 1}
        if not duplicated:
            return found
        # Ambiguous names designate nothing: drop them, never pick one.
        rows = tuple(row for row in found.rows if row.bsd not in duplicated)
        return Collection(rows, found.stable, False, (*found.errors, "duplicate BSD name"))

    def lookup(self, bsd: str) -> Media | None:
        wire.need(wire.BSD_NAME.fullmatch(bsd) is not None, "BSD name")
        obj = self._one(self._bsd_matching(MAIN_PORT, 0, bsd.encode("ascii")))
        if not obj:
            return None
        try:
            return self._describe(obj)
        finally:
            self._free(obj)

    def ancestry(self, roots: tuple[int, ...]) -> Ancestry:
        entries: dict[int, Entry] = {}
        pending: list[int] = []  # owned objects not yet described
        seen: set[int] = set()
        complete = True
        try:
            for root in roots:
                obj = self._one(self._id_matching(root))
                if not obj:
                    complete = False
                    continue
                pending.append(obj)
                seen.add(root)
            while pending:
                obj = pending.pop()
                try:
                    entry, parents = self._entry(obj)
                finally:
                    self._free(obj)
                entries[entry.registry_id] = entry
                for parent, parent_id in parents:
                    if parent_id in seen:
                        self._free(parent)
                    elif len(seen) >= MAX_ANCESTRY:
                        self._free(parent)
                        complete = False
                    else:
                        seen.add(parent_id)
                        pending.append(parent)
        finally:
            for obj in pending:
                self._free(obj)
        return Ancestry(entries, complete)

    def _entry(self, obj: int) -> tuple[Entry, list[tuple[int, int]]]:
        registry_id = self._registry_id(obj)
        name = C.create_string_buffer(wire.MAX_CLASS_NAME)
        code = self._class(obj, name)
        if code:
            raise NativeError(code, "IOObjectGetClass")
        class_name = wire.decode_class(name.raw)
        media = bool(self._conforms(obj, b"IOMedia"))
        whole = self._optional(obj, "Whole", "bool") if media else None
        iterator = _U32(0)
        code = self._parents(obj, SERVICE_PLANE, C.byref(iterator))
        if code or not iterator.value:
            raise NativeError(code, "IORegistryEntryGetParentIterator")
        parents: list[tuple[int, int]] = []
        try:
            while len(parents) < MAX_ANCESTRY:
                parent = int(self._next(iterator.value))
                if not parent:
                    break
                try:
                    parents.append((parent, self._registry_id(parent)))
                except BaseException:
                    self._free(parent)
                    raise
            valid = bool(self._valid(iterator.value)) and len(parents) < MAX_ANCESTRY
        except BaseException:
            for parent, _ in parents:
                self._free(parent)
            raise
        finally:
            self._free(iterator.value)
        ids = tuple(parent_id for _, parent_id in parents)
        return Entry(registry_id, class_name, media, whole, ids, valid), parents

    def mounts(self) -> tuple[Mount, ...]:
        count = self._getfsstat(None, 0, MNT_NOWAIT)
        if count < 0:
            raise NativeError(C.get_errno(), "getfsstat")
        for _ in range(3):
            capacity = min(count + 8, MAX_MOUNTS)
            table = (StatFS * capacity)()
            count = self._getfsstat(table, C.sizeof(table), MNT_NOWAIT)
            if count < 0:
                raise NativeError(C.get_errno(), "getfsstat")
            if count < capacity:
                return tuple(wire.mount_of(table[i]) for i in range(count))
            if capacity >= MAX_MOUNTS:
                break
            count *= 2
        raise Malformed("mount table unstable")

    def fstatfs(self, fd: int) -> Mount:
        entry = StatFS()
        if self._fstatfs(fd, C.byref(entry)) != 0:
            raise NativeError(C.get_errno(), "fstatfs")
        return wire.mount_of(entry)
