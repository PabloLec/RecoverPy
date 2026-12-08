"""Display helpers for recovered bytes (reference §16.5, §20.4). Pure.

They produce *display* text only: never used to decide whether a pattern is
present, never used for export. Non-printable characters (controls, escape
sequences, bidirectional overrides) are dropped so recovered data can never
drive the terminal.
"""


def decode_result(result: bytes) -> str:
    return result.decode("utf-8", errors="ignore")


def get_printable(result: str) -> str:
    return "".join([c for c in result.replace("\n", " ") if c.isprintable()])


def printable_line(data: bytes) -> str:
    """One-line preview: newlines become spaces."""
    return get_printable(decode_result(data))


def printable_block(data: bytes) -> str:
    """Multi-line preview: newlines and tabs kept, other controls dropped."""
    text = decode_result(data).replace("\r\n", "\n").replace("\t", "    ")
    return "\n".join(
        "".join(c for c in line if c.isprintable()) for line in text.split("\n")
    )


def printable_ratio(data: bytes) -> float:
    text = decode_result(data)
    if not text:
        return 0.0
    return sum(1 for c in text if c.isprintable() or c in "\n\t") / len(text)
