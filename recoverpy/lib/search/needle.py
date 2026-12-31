"""What is looked for in the bytes of the source, with or without case.

An exact needle is bytes. `CaselessNeedle` also accepts the other case of each
letter, accents and other alphabets included, in the encoding of the search.
A letter whose other case takes a different number of bytes, or several
letters ("ß" and "SS"), only matches as it was typed: every match has the
length of the needle, which the overlap between two reads relies on.

Python searches bytes about ten times faster than it runs a case-insensitive
regular expression. A window is therefore put in ASCII lower case once, and
the longest part of the needle that this makes unique is searched in it; each
candidate is then checked on the bytes really read.
"""

from __future__ import annotations

import re
from functools import cached_property

_MIN_PROBE = 3  # below, the expression alone is faster than its candidates


class CaselessNeedle:
    def __init__(self, text: str, codec: str) -> None:
        letters = [_forms(char, codec) for char in text]
        self._length = sum(len(forms[0]) for forms in letters)
        self._pattern = re.compile(b"".join(_either(forms) for forms in letters))
        self._probe, self._probe_at = _longest_probe(letters)

    def __len__(self) -> int:
        return self._length

    def find_in(self, window: Window, start: int, end: int) -> int:
        """First match entirely in window[start:end], or -1."""
        if len(self._probe) < _MIN_PROBE:
            found = self._pattern.search(window.data, start, end)
            return -1 if found is None else found.start()
        last = end - self._length + self._probe_at + len(self._probe)
        at = window.lowered.find(self._probe, start + self._probe_at, last)
        while at >= 0:
            candidate = at - self._probe_at
            if self._pattern.match(window.data, candidate, end):
                return candidate
            at = window.lowered.find(self._probe, at + 1, last)
        return -1


Needle = bytes | CaselessNeedle


class Window:
    """Bytes read from the source, in which needles are searched."""

    def __init__(self, data: bytes) -> None:
        self.data = data

    @cached_property
    def lowered(self) -> bytes:
        return self.data.lower()

    def find(self, needle: Needle, start: int = 0, end: int | None = None) -> int:
        """Like `bytes.find`, for positions that are not negative."""
        end = len(self.data) if end is None else min(end, len(self.data))
        if isinstance(needle, bytes):
            return self.data.find(needle, start, end)
        return needle.find_in(self, start, end)


def _forms(char: str, codec: str) -> list[bytes]:
    """The bytes of a letter, then those of its other case if they fit."""
    forms = [char.encode(codec)]
    for other in (char.lower(), char.upper()):
        try:
            encoded = other.encode(codec)
        except UnicodeEncodeError:
            continue
        if len(other) == 1 and len(encoded) == len(forms[0]) and encoded not in forms:
            forms.append(encoded)
    return forms


def _either(forms: list[bytes]) -> bytes:
    return b"(?:" + b"|".join(re.escape(form) for form in forms) + b")"


def _longest_probe(letters: list[list[bytes]]) -> tuple[bytes, int]:
    """The longest run of bytes that ASCII lower case makes the same in every
    form of the needle, and its position."""
    best, best_at = b"", 0
    run, run_at, position = b"", 0, 0
    for forms in letters:
        for column in zip(*(form.lower() for form in forms), strict=True):
            position += 1
            if len(set(column)) > 1:
                run, run_at = b"", position
                continue
            run += bytes(column[:1])
            if len(run) > len(best):
                best, best_at = run, run_at
    return best, best_at
