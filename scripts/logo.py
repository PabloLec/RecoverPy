"""Draw docs/assets/logo.svg from the letters of the application's logo.

Usage: uv run python scripts/logo.py
Everything is drawn as squares: the file needs no font.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from recoverpy.ui.theme import APRICOT, INK, PAPER
from recoverpy.ui.widgets.banner import ART, ART_WIDTH, noise

# 3 x 5 pixels per digit, one octal number per row.
_DIGITS = {
    "0": "75557", "1": "26227", "2": "71747", "3": "71717", "4": "55711", "5": "74717",
    "6": "74757", "7": "71222", "8": "75757", "9": "75717", "a": "75755", "b": "65656",
    "c": "74447", "d": "65556", "e": "74647", "f": "74644",
}  # fmt: skip

UNIT = 10  # a column of the letters; a line of text is two of them high
WIDTH, HEIGHT = 1280, 380
DIGIT = 4  # side of a pixel of the bytes


def _rows(char: str) -> tuple[bool, bool]:
    """Upper and lower halves of a character cell."""
    return char in "█▀", char in "█▄"


def _square(x: float, y: float, side: float) -> str:
    return f"M{x:g} {y:g}h{side:g}v{side:g}h-{side:g}z"


def letters(left: int, top: int) -> str:
    return "".join(
        _square(left + x * UNIT, top + (2 * y + half) * UNIT, UNIT)
        for y, line in enumerate(ART)
        for x, char in enumerate(line)
        for half, inked in enumerate(_rows(char))
        if inked
    )


def byte_path(left: float, top: float, byte: str) -> str:
    return "".join(
        _square(left + (4 * place + x) * DIGIT, top + y * DIGIT, DIGIT)
        for place, digit in enumerate(byte)
        for y, row in enumerate(_DIGITS[digit])
        for x in range(3)
        if int(row) >> (2 - x) & 1
    )


def draw() -> str:
    width, height = ART_WIDTH * UNIT, len(ART) * 2 * UNIT
    left, top = (WIDTH - width) // 2, (HEIGHT - height) // 2
    step_x, step_y = 44, 40
    field: list[str] = []
    for line in range(9):
        for index in range(28):
            x, y = 30 + index * step_x, 20 + line * step_y
            if left - 30 < x < left + width and top - 50 < y < top + height + 30:
                continue
            byte = f"{int(noise(index, line) * 256):02x}"
            opacity = 0.10 + 0.22 * noise(index, line + 90)
            field.append(f'<path opacity="{opacity:.2f}" d="{byte_path(x, y, byte)}"/>')
    return "\n".join(
        (
            (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
            'role="img" shape-rendering="crispEdges">'),
            "<title>RecoverPy</title>",
            (f'<rect width="{WIDTH}" height="{HEIGHT}" rx="28" fill="{INK}" '
            'shape-rendering="auto"/>'),
            f'<g fill="{PAPER}">',
            *field,
            "</g>",
            f'<path fill="{APRICOT}" d="{letters(left, top)}"/>',
            "</svg>",
            "",
        )
    )


if __name__ == "__main__":
    (ROOT / "docs" / "assets" / "logo.svg").write_text(draw(), encoding="utf-8")
