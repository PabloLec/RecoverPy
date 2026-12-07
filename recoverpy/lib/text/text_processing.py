"""String and byte helpers used by search and rendering layers (pure)."""


def decode_result(result: bytes) -> str:
    return result.decode("utf-8", errors="ignore")


def get_printable(result: str) -> str:
    return "".join([c for c in result.replace("\n", " ") if c.isprintable()])
