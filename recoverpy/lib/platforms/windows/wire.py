"""Pure decoders of Windows native replies (reference §14.6, §16.2, §21.2, §23.4).

No ctypes call and no Windows dependency: every function takes the bytes a
native call wrote and the count it reported, and either returns bounded,
consistent values or raises `Malformed`. Nothing is read past the reported
count, partial records are never returned and no structure is cast before
its length is checked. Layout offsets are the x64/arm64 SDK ones (§23.2).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from struct import unpack_from
from uuid import UUID

CAP = 16 << 20  # largest variable reply accepted
MAX_I64 = (1 << 63) - 1
MAX_WCHARS = 32768
MAX_ROWS = 8192
ERROR_INSUFFICIENT_BUFFER = 122
ERROR_MORE_DATA = 234

PARTITION_STYLE_MBR = 0
PARTITION_STYLE_GPT = 1
PARTITION_STYLE_RAW = 2
_MBR_SKIPPED = frozenset({0x00, 0x05, 0x0F, 0x85})  # unused and extended containers

# STORAGE_BUS_TYPE values (winioctl.h); anything newer is unknown.
BUS_NAMES = {
    0: "unknown",
    1: "scsi",
    2: "atapi",
    3: "ata",
    4: "1394",
    5: "ssa",
    6: "fibre",
    7: "usb",
    8: "raid",
    9: "iscsi",
    10: "sas",
    11: "sata",
    12: "sd",
    13: "mmc",
    14: "virtual",
    15: "file-backed virtual",
    16: "storage spaces",
    17: "nvme",
}
# Buses whose disk is a plausible physical endpoint as the OS sees it. A
# controller may still hide an aggregate: this is a hint, not a proof (§15.4).
DIRECT_BUSES = frozenset({1, 2, 3, 4, 7, 10, 11, 12, 13, 17})
VIRTUAL_BUSES = frozenset({14, 15})  # a disk whose bytes may be a file


class Malformed(ValueError):
    """A native reply is truncated, oversized or inconsistent."""


def need(ok: bool, detail: str = "invalid native reply") -> None:
    if not ok:
        raise Malformed(detail)


def payload(buffer: bytes | bytearray | memoryview, returned: int) -> memoryview:
    need(type(returned) is int and 0 <= returned <= min(len(buffer), CAP), "reply length")
    return memoryview(buffer)[:returned]


def _array(buffer: bytes, returned: int, head: int, stride: int, count_at: int) -> tuple[memoryview, int]:
    body = payload(buffer, returned)
    need(len(body) >= head, "reply header")
    count = unpack_from("<I", body, count_at)[0]
    need(count <= (len(body) - head) // stride, "reply count")
    return body, count


def span(start: int, length: int, size: int = MAX_I64, alignment: int = 1) -> tuple[int, int]:
    need(
        alignment > 0
        and 0 <= start <= size
        and 0 < length <= size - start
        and start % alignment == 0
        and length % alignment == 0,
        "extent",
    )
    return start, start + length


# --------------------------------------------------------------- fixed replies
def length_info(buffer: bytes, returned: int) -> int:
    """GET_LENGTH_INFORMATION: signed 64-bit length, must be positive."""
    body = payload(buffer, returned)
    need(len(body) >= 8, "length reply")
    value = unpack_from("<q", body)[0]
    need(0 < value <= MAX_I64, "length value")
    return value


def geometry_ex(buffer: bytes, returned: int) -> tuple[int, int]:
    """DISK_GEOMETRY_EX: (DiskSize, BytesPerSector); never cylinders."""
    body = payload(buffer, returned)
    need(len(body) >= 32, "geometry reply")
    sector = unpack_from("<I", body, 20)[0]
    size = unpack_from("<q", body, 24)[0]
    need(size > 0 and sector > 0, "geometry value")
    return size, sector


@dataclass(frozen=True, slots=True)
class DeviceNumber:
    device_type: int
    number: int
    partition: int  # 0xFFFFFFFF or 0 when not a partition


def device_number(buffer: bytes, returned: int) -> DeviceNumber:
    """STORAGE_DEVICE_NUMBER: three u32."""
    body = payload(buffer, returned)
    need(len(body) >= 12, "device number reply")
    return DeviceNumber(*unpack_from("<3I", body))


@dataclass(frozen=True, slots=True)
class Alignment:
    logical: int
    physical: int | None
    sector_offset: int


def alignment(buffer: bytes, returned: int) -> Alignment:
    """STORAGE_ACCESS_ALIGNMENT_DESCRIPTOR (7 DWORD); physical is optional."""
    body = payload(buffer, returned)
    need(len(body) >= 28, "alignment reply")
    version, size, _line, _line_offset, logical, physical, offset = unpack_from("<7I", body)
    need(28 <= version <= size <= len(body) and logical > 0, "alignment descriptor")
    known = physical if physical >= logical and physical % logical == 0 else None
    return Alignment(logical, known, offset)


@dataclass(frozen=True, slots=True)
class DeviceDescriptor:
    removable: bool
    bus: int
    vendor: str | None
    product: str | None

    @property
    def bus_name(self) -> str:
        return BUS_NAMES.get(self.bus, "unknown")


def descriptor(buffer: bytes, returned: int) -> DeviceDescriptor:
    """STORAGE_DEVICE_DESCRIPTOR. The serial number is deliberately not read."""
    body = payload(buffer, returned)
    need(len(body) >= 36, "descriptor reply")
    version, size = unpack_from("<II", body)
    need(36 <= version <= size <= len(body), "descriptor size")
    raw_length = unpack_from("<I", body, 32)[0]
    need(raw_length <= size - 36, "descriptor raw length")
    raw = bytes(body[:size])

    def label(position: int) -> str | None:
        offset = unpack_from("<I", raw, position)[0]
        if offset == 0 or not 36 <= offset < size:
            return None
        end = raw.find(b"\0", offset, size)
        if end < 0:
            return None
        try:
            text = raw[offset:end].decode("ascii").strip()
        except UnicodeDecodeError:
            return None
        return text or None

    return DeviceDescriptor(bool(raw[10]), unpack_from("<I", raw, 28)[0], label(12), label(16))


def descriptor_size(buffer: bytes, returned: int) -> int:
    """STORAGE_DESCRIPTOR_HEADER.Size, to requery with a large enough buffer."""
    body = payload(buffer, returned)
    need(len(body) >= 8, "descriptor header")
    size = unpack_from("<I", body, 4)[0]
    need(36 <= size <= 1 << 20, "descriptor header size")
    return size


# ------------------------------------------------------------ variable replies
@dataclass(frozen=True, slots=True)
class Partition:
    start: int
    end: int
    number: int
    guid: UUID | None
    name: str | None


def drive_layout(
    buffer: bytes, returned: int, size: int, sector: int
) -> tuple[int, tuple[Partition, ...]]:
    """DRIVE_LAYOUT_INFORMATION_EX: data partitions inside the disk, sorted.

    Unused and extended MBR entries and zero-type GPT entries are skipped;
    any malformed or overlapping data entry rejects the whole layout.
    """
    body, count = _array(buffer, returned, 48, 144, 4)
    style = unpack_from("<I", body)[0]
    need(style in (0, 1, 2) and (style != PARTITION_STYLE_RAW or count == 0), "layout style")
    if style == PARTITION_STYLE_GPT and count:
        usable_start, usable_length = unpack_from("<qq", body, 24)
        usable = span(usable_start, usable_length, size, sector)
    else:
        usable = (0, size)
    parts: list[Partition] = []
    ids: set[UUID] = set()
    numbers: set[int] = set()
    for index in range(count):
        position = 48 + 144 * index
        entry_style, start, length, number = unpack_from("<I4xqqI", body, position)
        need(entry_style == style, "entry style")
        guid: UUID | None = None
        name: str | None = None
        if entry_style == PARTITION_STYLE_MBR:
            if body[position + 32] in _MBR_SKIPPED:
                continue
        else:
            kind = UUID(bytes_le=bytes(body[position + 32 : position + 48]))
            if kind.int == 0:
                continue
            guid = UUID(bytes_le=bytes(body[position + 48 : position + 64]))
            need(guid.int != 0 and guid not in ids, "partition id")
            ids.add(guid)
            raw_name = bytes(body[position + 72 : position + 144])
            try:
                name = raw_name.decode("utf-16-le", "strict").split("\0", 1)[0] or None
            except UnicodeDecodeError:
                name = None
        low, high = span(start, length, size, sector)
        need(usable[0] <= low < high <= usable[1], "partition outside usable area")
        need(number > 0 and number not in numbers, "partition number")
        numbers.add(number)
        parts.append(Partition(low, high, number, guid, name))
    parts.sort(key=lambda part: part.start)
    need(all(a.end <= b.start for a, b in pairwise(parts)), "overlap")
    return style, tuple(parts)


@dataclass(frozen=True, slots=True)
class Extent:
    disk: int
    start: int
    end: int


def disk_extents(buffer: bytes, returned: int) -> tuple[Extent, ...]:
    """VOLUME_DISK_EXTENTS: at least one extent; never concatenated."""
    body, count = _array(buffer, returned, 8, 24, 0)
    need(count > 0, "no extent")
    out: list[Extent] = []
    for index in range(count):
        disk, start, length = unpack_from("<I4xqq", body, 8 + 24 * index)
        low, high = span(start, length)
        out.append(Extent(disk, low, high))
    return tuple(out)


def file_id(buffer: bytes, returned: int) -> tuple[int, bytes]:
    """FILE_ID_INFO: (volume serial, 128-bit file id)."""
    body = payload(buffer, returned)
    need(len(body) >= 24, "file id reply")
    return unpack_from("<Q", body)[0], bytes(body[8:24])


def retry(call: Callable[[int], bytes], initial: int = 4096, cap: int = CAP) -> bytes:
    """Grow a variable reply buffer on ERROR_MORE_DATA/INSUFFICIENT_BUFFER.

    `call(capacity)` returns the bytes written or raises OSError with
    `winerror`. Any other error propagates; no partial reply is returned.
    """
    capacity = initial
    while True:
        try:
            reply = call(capacity)
        except OSError as error:
            if getattr(error, "winerror", None) not in (ERROR_INSUFFICIENT_BUFFER, ERROR_MORE_DATA):
                raise
            if capacity >= cap:
                raise Malformed("reply budget") from None
            capacity = min(cap, capacity * 2)
            continue
        need(len(reply) <= capacity, "reply overrun")
        return reply


# ------------------------------------------------------------- UTF-16 strings
def utf16(units: bytes) -> str:
    try:
        return units.decode("utf-16-le", "strict")
    except UnicodeDecodeError as error:
        raise Malformed("invalid UTF-16") from error


def _unit(buffer: bytes, index: int) -> int:
    return buffer[2 * index] | (buffer[2 * index + 1] << 8)


def multi_sz(buffer: bytes, count: int, *, exact: bool = False) -> tuple[str, ...]:
    """MULTI_SZ of `count` WCHAR written by the API (not `.value`, which
    stops at the first string). `exact`: nothing but NULs after the list."""
    need(type(count) is int and 0 < count and 2 * count <= len(buffer), "MULTI_SZ size")
    out: list[str] = []
    start = 0
    for index in range(count):
        if _unit(buffer, index) != 0:
            continue
        if start == index:
            if exact:
                need(all(_unit(buffer, j) == 0 for j in range(index + 1, count)), "MULTI_SZ tail")
            return tuple(out)
        need(len(out) < MAX_ROWS, "MULTI_SZ rows")
        out.append(utf16(buffer[2 * start : 2 * index]))
        start = index + 1
    raise Malformed("unterminated MULTI_SZ")


def one_sz(buffer: bytes) -> str:
    """First NUL-terminated, non-empty string of a WCHAR buffer."""
    for index in range(len(buffer) // 2):
        if _unit(buffer, index) == 0:
            need(index > 0, "empty name")
            return utf16(buffer[: 2 * index])
    raise Malformed("unterminated name")


_GUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_VOLUME_ROOT = re.compile(r"\\\\\?\\Volume\{(" + _GUID + r")\}\\", re.ASCII | re.IGNORECASE)


def volume_name(name: str) -> str:
    """A `\\\\?\\Volume{GUID}\\` name as FindFirstVolumeW returns it."""
    need(_VOLUME_ROOT.fullmatch(name) is not None, "volume name")
    return name


def volume_guid(path: str) -> str:
    """GUID of a `\\\\?\\Volume{GUID}\\...` final path (VOLUME_NAME_GUID)."""
    need(0 < len(path) < MAX_WCHARS, "path budget")
    match = _VOLUME_ROOT.match(path)
    if match is None:
        raise Malformed("not a volume GUID path")
    return match.group(1).lower()


def final_path(buffer: bytes, written: int) -> str:
    """GetFinalPathNameByHandleW result of `written` WCHAR (terminator excluded)."""
    need(type(written) is int and 0 < written and 2 * written + 2 <= len(buffer), "final path size")
    need(_unit(buffer, written) == 0, "final path terminator")
    need(all(_unit(buffer, i) != 0 for i in range(written)), "embedded NUL")
    return utf16(buffer[: 2 * written])
