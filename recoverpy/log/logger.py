"""RecoverPy logging: a named logger that never writes to disk implicitly.

The application may handle very sensitive content, so log records must only
carry technical facts (event names, counts, sizes, offsets, error classes and
native codes). Never log searched text, recovered bytes, previews or full
user paths. `--debug` keeps a bounded in-memory ring buffer instead of the v2
predictable file in the temporary directory.
"""

from __future__ import annotations

import logging
from collections import deque
from threading import Lock

LOGGER_NAME = "recoverpy"
RING_CAPACITY = 256
_MAX_MESSAGE_CHARS = 1024
_FORMAT = "%(asctime)s %(levelname)s [%(threadName)s] %(message)s"

log = logging.getLogger(LOGGER_NAME)
log.addHandler(logging.NullHandler())
log.propagate = False


class RingBufferHandler(logging.Handler):
    """Keep the last `capacity` formatted records in memory only."""

    def __init__(self, capacity: int = RING_CAPACITY) -> None:
        super().__init__()
        self._records: deque[str] = deque(maxlen=capacity)
        self._records_lock = Lock()
        self.setFormatter(logging.Formatter(_FORMAT))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)[:_MAX_MESSAGE_CHARS]
        except Exception:  # noqa: BLE001 - formatting must never crash the app
            line = f"{record.levelname} <unformattable log record>"
        with self._records_lock:
            self._records.append(line)

    def snapshot(self) -> tuple[str, ...]:
        with self._records_lock:
            return tuple(self._records)


def configure(debug: bool) -> RingBufferHandler | None:
    """Install the debug ring buffer when requested; never a file handler."""
    for handler in list(log.handlers):
        if isinstance(handler, RingBufferHandler):
            log.removeHandler(handler)
    if not debug:
        log.setLevel(logging.CRITICAL)
        return None
    handler = RingBufferHandler()
    log.addHandler(handler)
    log.setLevel(logging.DEBUG)
    return handler


def error_tag(error: BaseException) -> str:
    """Redacted description of an exception: class name and native code only.

    `str(error)` usually embeds paths or data, so it is never logged.
    """
    errno = getattr(error, "errno", None)
    winerror = getattr(error, "winerror", None)
    parts = [type(error).__name__]
    if isinstance(errno, int):
        parts.append(f"errno={errno}")
    if isinstance(winerror, int):
        parts.append(f"winerror={winerror}")
    return " ".join(parts)
