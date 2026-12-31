"""Draw docs/assets/logo.svg from the logo of the application.

Usage: uv run python scripts/logo.py
Everything is drawn as dots: the file needs no font.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from recoverpy.ui.dot_font import LOGO
from recoverpy.ui.theme import APRICOT, INK, PAPER
from recoverpy.ui.widgets.banner import DEPTH, noise
from recoverpy.ui.widgets.dots import shape_dots

WIDTH, HEIGHT = 1280, 360
PITCH = 6
GRAINS = 420


def circles(dots: set[tuple[int, int]], left: float, top: float) -> str:
    """One path of round dots, as short as possible."""
    radius = PITCH * 0.43
    turn = f"a{radius:.2f} {radius:.2f} 0 1 0 "
    return "".join(
        f"M{left + x * PITCH:g} {top + y * PITCH:g}{turn}{2 * radius:.2f} 0{turn}-{2 * radius:.2f} 0"
        for x, y in sorted(dots)
    )


def draw() -> str:
    letters = set(shape_dots(LOGO))
    depth = {(x + step, y + step) for x, y in letters for step in range(1, DEPTH + 1)}
    around = {(x + dx, y + dy) for x, y in letters for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    width, height = (len(LOGO[0]) + DEPTH) * PITCH, (len(LOGO) + DEPTH) * PITCH
    left, top = (WIDTH - width) / 2, (HEIGHT - height) / 2
    grains: list[str] = []
    for index in range(GRAINS):
        x, y = noise(index, 1) * WIDTH, noise(index, 2) * HEIGHT
        if left - 20 < x < left + width + 14 and top - 20 < y < top + height + 14:
            continue
        opacity = 0.08 + 0.4 * noise(index, 3) ** 2
        grains.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="2.6" opacity="{opacity:.2f}"/>')
    return "\n".join(
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" role="img">',
            "<title>RecoverPy</title>",
            ('<defs><linearGradient id="light" x1="0" y1="0" x2="0" y2="1">'
            f'<stop stop-color="#FFC79C"/><stop offset="1" stop-color="{APRICOT}"/>'
            "</linearGradient></defs>"),
            f'<rect width="{WIDTH}" height="{HEIGHT}" rx="36" fill="{INK}"/>',
            f'<g fill="{PAPER}">{"".join(grains)}</g>',
            f'<path fill="{APRICOT}" opacity="0.38" d="{circles(depth - around, left, top)}"/>',
            f'<path fill="url(#light)" d="{circles(letters, left, top)}"/>',
            "</svg>",
            "",
        )
    )


if __name__ == "__main__":
    (ROOT / "docs" / "assets" / "logo.svg").write_text(draw(), encoding="utf-8")
