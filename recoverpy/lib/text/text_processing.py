"""Display forms of recovered bytes and of untrusted names (reference §16.5, §20.4). Pure.

They produce *display* text only: never used to decide whether a pattern is
present, never used for export, never turned back into a path. Nothing that
could drive the terminal survives (controls, escape sequences, bidirectional
overrides), and nothing is silently dropped either: a byte that is not
readable text stays visible as a placeholder, so two pieces of text separated
by binary data never look contiguous.
"""

UNREADABLE = "·"
"""Shown for each control character or NUL in recovered data."""

_INVALID = "�"


def _decode(data: bytes) -> str:
    # Each invalid UTF-8 sequence becomes U+FFFD (shown, never dropped).
    return data.decode("utf-8", errors="replace")


def _visible(char: str) -> str:
    return char if char.isprintable() else UNREADABLE


def printable_line(data: bytes) -> str:
    """One-line preview of recovered bytes: line breaks become spaces."""
    text = _decode(data).replace("\r\n", " ").replace("\n", " ")
    return "".join(_visible(char) for char in text)


def printable_block(data: bytes) -> str:
    """Multi-line preview of recovered bytes: line breaks and tabs kept."""
    text = _decode(data).replace("\r\n", "\n").replace("\t", "    ")
    return "\n".join("".join(_visible(char) for char in line) for line in text.split("\n"))


def printable_ratio(data: bytes) -> float:
    """Share of the decoded characters that are readable text."""
    text = _decode(data)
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
