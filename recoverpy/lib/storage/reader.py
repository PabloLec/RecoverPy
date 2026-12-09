"""Bounded positional reads over a native transport (reference §14.4, §22.2).

Contract:
- transfers are planned by `geometry.plan_read` (aligned, at most 8 MiB each);
- an ordinary file may return a positive short count: the rest is read from
  the exact remaining position; zero bytes inside the known size is a
  SHORT_READ, never a normal end of file;
- a raw transfer must return exactly the requested count. A block device
  returns a positive short count when a later sector of the request failed
  (Linux reports the bytes transferred before the error): that is a
  READ_ERROR at the first byte not returned, and the bytes are never
  stitched with a second request;
- a failure after the first segment returns nothing for that request;
- nothing is padded, no zero is invented.
"""

from __future__ import annotations

from collections.abc import Callable

from recoverpy.lib.storage.contracts import Checkpoint
from recoverpy.lib.storage.errors import ErrorKind, Stage, StorageError
from recoverpy.lib.storage.geometry import View, plan_read

ReadNative = Callable[[int, int], bytes]


def _short(offset: int, length: int, detail: str) -> StorageError:
    return StorageError(
        ErrorKind.SHORT_READ, Stage.READ, offset=offset, length=length, detail=detail
    )


def _checked(data: object, offset: int, length: int) -> bytes:
    if type(data) is not bytes or len(data) > length:
        raise _short(offset, length, "invalid transfer result")
    if not data:
        raise _short(offset, length, "no data inside the announced size")
    return data


def read_view(
    view: View,
    read_native: ReadNative,
    offset: int,
    length: int,
    *,
    exact: bool,
    raw: bool,
    checkpoint: Checkpoint,
) -> bytes:
    """Read [offset, offset + length) of `view` (clipped unless `exact`)."""
    if not raw and view.alignment != 1:
        raise StorageError(ErrorKind.INVALID_GEOMETRY, Stage.READ, detail="file alignment")
    segments = plan_read(view, offset, length, exact=exact)
    chunks: list[bytes] = []
    for segment in segments:
        checkpoint()
        data = _checked(read_native(segment.offset, segment.length), segment.offset, segment.length)
        if len(data) != segment.length:
            if raw:
                raise StorageError(
                    ErrorKind.READ_ERROR,
                    Stage.READ,
                    offset=segment.offset + len(data),
                    length=segment.length - len(data),
                    detail="raw short transfer",
                )
            staging = bytearray(segment.length)
            done = len(data)
            staging[:done] = data
            while done < segment.length:
                checkpoint()
                position, wanted = segment.offset + done, segment.length - done
                data = _checked(read_native(position, wanted), position, wanted)
                staging[done : done + len(data)] = data
                done += len(data)
            data = bytes(staging)
        chunks.append(data[segment.start : segment.end])
    return b"".join(chunks)
