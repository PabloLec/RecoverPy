"""Display forms of recovered bytes and of untrusted names (reference §16.5, §20.4). Pure.

They produce *display* text only: never used to decide whether a pattern is
present, never used for export, never turned back into a path. Nothing that
could drive the terminal survives (controls, escape sequences, bidirectional
overrides), and nothing is silently dropped either: a byte that is not
readable text stays visible as a placeholder, so two pieces of text separated
by binary data never look contiguous.
"""

from __future__ import annotations

from dataclasses import dataclass

UNREADABLE = "·"
"""Shown for each control character or NUL in recovered data."""

_INVALID = "�"
_CODECS = frozenset({"utf-8", "utf-16-le", "utf-16-be", "cp1252"})


@dataclass(frozen=True, slots=True)
class TextForm:
    """How recovered bytes are read as text: a codec, and for a two-byte
    encoding the parity of the code units (that of the match the bytes were
    found with, in absolute source offsets)."""

    codec: str = "utf-8"
    unit: int = 1
    parity: int = 0

    def __post_init__(self) -> None:
        if self.codec not in _CODECS:
            raise ValueError("codec")
        if self.unit not in (1, 2) or not 0 <= self.parity < self.unit:
            raise ValueError("unit")

    def aligned_to(self, offset: int) -> TextForm:
        """The same encoding, with the code units of a match at `offset`."""
        return TextForm(self.codec, self.unit, offset % self.unit)

    def lead(self, offset: int) -> int:
        """Bytes before the first code unit of data starting at `offset`."""
        return (self.parity - offset) % self.unit

    def decode(self, data: bytes, offset: int, errors: str) -> tuple[int, str]:
        lead = self.lead(offset)
        return lead, data[lead:].decode(self.codec, errors=errors)


UTF8 = TextForm()


def _decode(data: bytes, form: TextForm, offset: int) -> str:
    # Each invalid sequence becomes U+FFFD (shown, never dropped); a byte
    # before the first code unit is shown as unreadable.
    lead, text = form.decode(data, offset, "replace")
    return UNREADABLE * lead + text


def _visible(char: str) -> str:
    return char if char.isprintable() else UNREADABLE


def printable_line(data: bytes, form: TextForm = UTF8, offset: int = 0) -> str:
    """One-line preview of recovered bytes found at `offset`: line breaks
    become spaces."""
    text = _decode(data, form, offset).replace("\r\n", " ").replace("\n", " ")
    return "".join(_visible(char) for char in text)


def printable_block(data: bytes, form: TextForm = UTF8, offset: int = 0) -> str:
    """Multi-line preview of recovered bytes: line breaks and tabs kept."""
    text = _decode(data, form, offset).replace("\r\n", "\n").replace("\t", "    ")
    return "\n".join("".join(_visible(char) for char in line) for line in text.split("\n"))


def printable_ratio(data: bytes, form: TextForm = UTF8, offset: int = 0) -> float:
    """Share of the decoded characters that are readable text."""
    text = form.decode(data, offset, "replace")[1]
    if not text:
        return 0.0
    readable = sum(1 for char in text if char in "\n\t" or (char.isprintable() and char != _INVALID))
    return readable / len(text)


def printable_label(text: str) -> str:
    """Display form of a name, mount point or path (never parsed back).

    Printable characters, accents and other scripts are kept as they are;
    every other character (line break, escape, bidirectional override, lone
    surrogate...) is shown as its escape so the label cannot mislead.
    """
    return "".join(char if char.isprintable() else _escape(char) for char in text)


def _escape(char: str) -> str:
    code = ord(char)
    if code <= 0xFF:
        return f"\\x{code:02x}"
    if code <= 0xFFFF:
        return f"\\u{code:04x}"
    return f"\\U{code:08x}"
