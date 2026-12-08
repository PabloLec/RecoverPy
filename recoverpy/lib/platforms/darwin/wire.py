"""Pure Darwin decoders and layouts (reference §9, §14.7, §18.2, §21.5).

Nothing here calls the system: the ctypes surface (`iokit.py`) hands raw
replies to these functions, and the tests feed them on any platform.

- CFString extents are decoded from exactly the bytes CFStringGetBytes
  reports, never from a NUL-terminated `.value`; a BSD name is strict ASCII
  of the exact UTF-16 length and matches `disk[0-9]+(s[0-9]+)*`.
- `collect` owns an IOKit iterator and every object it returns: a zero from
  IOIteratorNext ends a collection only if the iterator is still valid;
  otherwise the whole collection restarts (bounded) and generations are
  never merged.
- DKIOC request codes are encoded from the BSD `_IOR` macro of
  <sys/ioccom.h>, not copied from Linux.
- `StatFS` is the 64-bit inode `struct statfs` of <sys/mount.h>.
"""

from __future__ import annotations

import ctypes as C
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

BSD_NAME = re.compile(r"disk[0-9]+(?:s[0-9]+)*")
MAX_BSD_UNITS = 128
MAX_BSD_BYTES = 1024
MAX_TEXT_UNITS = 4096
MAX_TEXT_BYTES = 64 << 10
MAX_CLASS_NAME = 128  # io_name_t
INVENTORY_CAP = 4096
INVENTORY_ATTEMPTS = 3


class Malformed(ValueError):
    """A reply that cannot be trusted; the field (or row) becomes unknown."""


def need(condition: bool, detail: str) -> None:
    if not condition:
        raise Malformed(detail)


# ------------------------------------------------------------------ strings
def decode_bsd(payload: bytes, units: int, converted: int, used: int) -> str:
    """BSD Name from a CFStringGetBytes reply (§21.5)."""
    need(0 < units <= MAX_BSD_UNITS and converted == units, "BSD name extent")
    need(0 <= used <= len(payload) <= MAX_BSD_BYTES, "BSD name extent")
    try:
        name = payload[:used].decode("ascii", "strict")
    except UnicodeDecodeError:
        raise Malformed("BSD name not ASCII") from None
    need(len(name) == units and BSD_NAME.fullmatch(name) is not None, "BSD name")
    return name


def decode_text(payload: bytes, units: int, converted: int, used: int) -> str:
    """A display string (never a locator): exact UTF-8 extent, no NUL."""
    need(0 <= units <= MAX_TEXT_UNITS and converted == units, "text extent")
    need(0 <= used <= len(payload) <= MAX_TEXT_BYTES, "text extent")
    try:
        text = payload[:used].decode("utf-8", "strict")
    except UnicodeDecodeError:
        raise Malformed("text not UTF-8") from None
    need("\0" not in text, "text contains NUL")
    return text


def decode_class(raw: bytes) -> str:
    """io_name_t: NUL-terminated ASCII inside a 128-byte buffer."""
    need(len(raw) <= MAX_CLASS_NAME, "class name size")
    end = raw.find(b"\0")
    need(0 < end, "class name terminator")
    try:
        return raw[:end].decode("ascii", "strict")
    except UnicodeDecodeError:
        raise Malformed("class name not ASCII") from None


def bsd_of_mount_source(source: bytes) -> str | None:
    """`/dev/diskNsM` of a statfs entry, or None (network, devfs, synthetic)."""
    if not source.startswith(b"/dev/"):
        return None
    try:
        name = source[5:].decode("ascii", "strict")
    except UnicodeDecodeError:
        return None
    return name if BSD_NAME.fullmatch(name) else None


# ---------------------------------------------------------------- iterators
T = TypeVar("T")
H = TypeVar("H")


@dataclass(frozen=True, slots=True)
class Collection(Generic[T]):
    rows: tuple[T, ...]
    stable: bool  # the iterator reached a valid end (never "complete topology")
    complete: bool  # stable, and no row was dropped or capped
    errors: tuple[str, ...]


def collect(
    factory: Callable[[], H],
    next_object: Callable[[H], H | None],
    valid: Callable[[H], bool],
    describe: Callable[[H], T | None],
    release: Callable[[H], None],
    *,
    attempts: int = INVENTORY_ATTEMPTS,
    cap: int = INVENTORY_CAP,
) -> Collection[T]:
    """Own the iterator and every object returned by `next_object` (§18.2).

    `describe` may raise `Malformed`: that row is dropped and the collection
    is incomplete. A row value of None means "not a candidate" (no BSD node
    published yet) and is not an error.
    """
    rows: tuple[T, ...] = ()
    errors: tuple[str, ...] = ()
    for _ in range(attempts):
        rows, errors, stable = _collect_once(factory, next_object, valid, describe, release, cap)
        if stable:
            return Collection(rows, True, not errors, errors)
    return Collection(rows, False, False, errors)


def _collect_once(
    factory: Callable[[], H],
    next_object: Callable[[H], H | None],
    valid: Callable[[H], bool],
    describe: Callable[[H], T | None],
    release: Callable[[H], None],
    cap: int,
) -> tuple[tuple[T, ...], tuple[str, ...], bool]:
    """One pass over a fresh iterator: rows, errors, and whether it ended
    validly (an invalidated iterator or the cap makes the pass unstable)."""
    rows: list[T] = []
    errors: list[str] = []
    iterator = factory()
    try:
        for index in range(cap + 1):
            item = next_object(iterator)
            if not item:
                if valid(iterator):
                    return tuple(rows), tuple(errors), True
                errors.append("iterator invalidated")
                break
            try:
                if index == cap:
                    errors.append("inventory cap reached")
                    break
                try:
                    row = describe(item)
                except Malformed as failure:
                    errors.append(str(failure))
                else:
                    if row is not None:
                        rows.append(row)
            finally:
                release(item)
    finally:
        release(iterator)
    return tuple(rows), tuple(errors), False


# ------------------------------------------------------------------- ioctls
IOC_OUT = 0x40000000
IOCPARM_MASK = 0x1FFF


def ior(group: str, number: int, size: int) -> int:
    """`_IOR(g, n, t)` of Darwin <sys/ioccom.h>."""
    return IOC_OUT | ((size & IOCPARM_MASK) << 16) | (ord(group) << 8) | number


DKIOCGETBLOCKSIZE = ior("d", 24, 4)  # uint32_t
DKIOCGETBLOCKCOUNT = ior("d", 25, 8)  # uint64_t
DKIOCGETPHYSICALBLOCKSIZE = ior("d", 77, 4)  # uint32_t
CONTROL_CODES = frozenset({DKIOCGETBLOCKSIZE, DKIOCGETBLOCKCOUNT, DKIOCGETPHYSICALBLOCKSIZE})


# ------------------------------------------------------------------- statfs
MNAMELEN = 1024
MFSTYPENAMELEN = 16


class StatFS(C.Structure):
    """`struct statfs` with 64-bit inodes (__DARWIN_INODE64), 2168 bytes."""

    _fields_ = [
        ("bsize", C.c_uint32),
        ("iosize", C.c_int32),
        ("blocks", C.c_uint64),
        ("bfree", C.c_uint64),
        ("bavail", C.c_uint64),
        ("files", C.c_uint64),
        ("ffree", C.c_uint64),
        ("fsid", C.c_int32 * 2),
        ("owner", C.c_uint32),
        ("type", C.c_uint32),
        ("flags", C.c_uint32),
        ("fssubtype", C.c_uint32),
        ("fstypename", C.c_char * MFSTYPENAMELEN),
        ("mntonname", C.c_char * MNAMELEN),
        ("mntfromname", C.c_char * MNAMELEN),
        ("flags_ext", C.c_uint32),
        ("reserved", C.c_uint32 * 7),
    ]


@dataclass(frozen=True, slots=True)
class Mount:
    source: bytes  # f_mntfromname
    point: bytes  # f_mntonname
    fstype: bytes  # f_fstypename
    fsid: tuple[int, int]


def _field(raw: bytes) -> bytes:
    end = raw.find(b"\0")
    need(end >= 0, "statfs string terminator")
    return raw[:end]


def mount_of(entry: StatFS) -> Mount:
    """Copy one statfs entry (the caller's buffer may be reused)."""
    raw = bytes(entry)

    def text(name: str, size: int) -> bytes:
        offset: int = getattr(StatFS, name).offset
        return _field(raw[offset : offset + size])

    return Mount(
        text("mntfromname", MNAMELEN),
        text("mntonname", MNAMELEN),
        text("fstypename", MFSTYPENAMELEN),
        (int(entry.fsid[0]), int(entry.fsid[1])),
    )
