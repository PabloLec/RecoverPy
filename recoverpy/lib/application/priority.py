"""The interface goes first.

Python runs one thread at a time. While the interface draws an image, a search
that goes on would make it two or three times longer, and the animations
stutter. The search therefore waits, between two reads, until the image is
drawn: for the work of the processor the total is the same, only the order
changes. Its wait is bounded, so that it goes on whatever the interface does.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from threading import Event

_LONGEST_WAIT = 0.05  # seconds, for each read


class InterfacePriority:
    def __init__(self) -> None:
        self._free = Event()
        self._free.set()

    @contextmanager
    def drawing(self) -> Generator[None]:
        self._free.clear()
        try:
            yield
        finally:
            self._free.set()

    def give_way(self) -> None:
        """Called by the search between two reads."""
        self._free.wait(_LONGEST_WAIT)
