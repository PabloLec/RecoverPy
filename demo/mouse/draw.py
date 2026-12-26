"""Draws the mouse pointer in the images that VHS recorded.

run.py marks the pointer with the terminal cursor, which moves from cell to cell.
Here each mark becomes an arrow, along a smooth line, with a ring at each click.

Usage: draw.py FRAMES_DIRECTORY
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

SCALE = 4  # drawn larger then reduced, for smooth edges
ARROW = [(0, 0), (0, 25), (5.8, 19.6), (9.7, 28.6), (14, 26.8), (10.1, 18), (18, 18)]
PAPER, INK = (255, 255, 255), (21, 18, 16)
RING_FRAMES = 9
FADE_FRAMES = 5
SMOOTHING = (1, 2, 3, 2, 1)
LONGEST_GAP = 3  # frames taken while the screen was being redrawn


@dataclass
class Pointer:
    x: float
    y: float
    pressed: bool


def read_pointers(frames: list[Path]) -> list[Pointer | None]:
    boxes = [Image.open(frame).getchannel("A").getbbox() for frame in frames]
    sizes = [(right - left, bottom - top) for left, top, right, bottom in filter(None, boxes)]
    cell_width = max((width for width, _ in sizes), default=0)
    cell_height = max((height for _, height in sizes), default=0)

    def pointer(box: tuple[int, int, int, int] | None) -> Pointer | None:
        if box is None:
            return None
        left, top, right, bottom = box
        pressed = right - left < cell_width / 2
        if not pressed and bottom - top > cell_height / 2:
            return None  # the block cursor of the shell
        return Pointer(left + cell_width / 2, bottom - cell_height / 2, pressed)

    return [pointer(box) for box in boxes]


def fill_gaps(pointers: list[Pointer | None]) -> None:
    last: int | None = None
    for index, pointer in enumerate(pointers):
        if pointer is None:
            continue
        if last is not None and 1 < index - last <= LONGEST_GAP + 1:
            pointers[last + 1:index] = [pointers[last]] * (index - last - 1)
        last = index


def smooth(pointers: list[Pointer | None], index: int) -> tuple[float, float]:
    """Average with the neighbours: the cells no longer show."""
    reach = len(SMOOTHING) // 2
    x = y = total = 0.0
    for offset, weight in enumerate(SMOOTHING, -reach):
        neighbour = pointers[index + offset] if 0 <= index + offset < len(pointers) else None
        if neighbour:
            x, y, total = x + weight * neighbour.x, y + weight * neighbour.y, total + weight
    return x / total, y / total


def draw_ring(image: Image.Image, x: float, y: float, age: int) -> None:
    progress = age / RING_FRAMES
    radius = 8 + 24 * (1 - (1 - progress) ** 2)
    box = [round(value * SCALE) for value in (x - radius, y - radius, x + radius, y + radius)]
    ImageDraw.Draw(image).ellipse(
        box, outline=(*PAPER, round(255 * (1 - progress))), width=round(3.5 * SCALE)
    )


def draw_arrow(image: Image.Image, x: float, y: float, size: float, opacity: float) -> None:
    layer = Image.new("RGBA", image.size, (*INK, 0))
    points = [((x + dx * size) * SCALE, (y + dy * size) * SCALE) for dx, dy in ARROW]
    drawing = ImageDraw.Draw(layer)
    drawing.line([*points, *points[:2]], fill=(*INK, 255), width=5 * SCALE, joint="curve")
    drawing.polygon(points, fill=(*PAPER, 255))
    layer.putalpha(layer.getchannel("A").point(lambda alpha: round(alpha * opacity)))
    image.alpha_composite(layer)


def draw(frame: Path, x: float, y: float, *, pressed: bool, seen: int, click: int | None) -> None:
    size = Image.open(frame).size
    left, top, side = round(x) - 40, round(y) - 40, 80
    tile = Image.new("RGBA", (side * SCALE, side * SCALE), (*INK, 0))
    if click is not None and click < RING_FRAMES:
        draw_ring(tile, x - left, y - top, click)
    draw_arrow(tile, x - left, y - top, 0.86 if pressed else 1, min(1, seen / FADE_FRAMES))
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    image.paste(tile.resize((side, side), Image.Resampling.LANCZOS), (left, top))
    image.save(frame, compress_level=1)


def main(directory: Path) -> None:
    frames = sorted(directory.glob("frame-cursor-*.png"))
    pointers = read_pointers(frames)
    fill_gaps(pointers)
    seen, click, was_pressed = 0, None, False
    for index, (frame, pointer) in enumerate(zip(frames, pointers, strict=True)):
        if pointer is None:
            seen, click, was_pressed = 0, None, False
            continue
        seen += 1
        if pointer.pressed and not was_pressed:
            click = 0
        elif click is not None:
            click += 1
        was_pressed = pointer.pressed
        x, y = smooth(pointers, index)
        draw(frame, x, y, pressed=pointer.pressed, seen=seen, click=click)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
