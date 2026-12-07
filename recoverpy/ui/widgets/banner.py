"""Animated gradient "RecoverPy" banner shown on the landing screen."""

from __future__ import annotations

from typing import ClassVar

from textual.color import Color, Gradient
from textual.content import Content
from textual.geometry import Size
from textual.reactive import reactive
from textual.style import Style
from textual.timer import Timer
from textual.widget import Widget

from recoverpy.ui.theme import brand_gradient

# Glyphs of the "ANSI Shadow" figlet font, one list of rows per letter.
_GLYPHS: dict[str, tuple[str, ...]] = {
    "R": ("██████╗ ", "██╔══██╗", "██████╔╝", "██╔══██╗", "██║  ██║", "╚═╝  ╚═╝"),
    "E": ("███████╗", "██╔════╝", "█████╗  ", "██╔══╝  ", "███████╗", "╚══════╝"),
    "C": (" ██████╗", "██╔════╝", "██║     ", "██║     ", "╚██████╗", " ╚═════╝"),
    "O": (
        " ██████╗ ",
        "██╔═══██╗",
        "██║   ██║",
        "██║   ██║",
        "╚██████╔╝",
        " ╚═════╝ ",
    ),
    "V": (
        "██╗   ██╗",
        "██║   ██║",
        "██║   ██║",
        "╚██╗ ██╔╝",
        " ╚████╔╝ ",
        "  ╚═══╝  ",
    ),
    "P": ("██████╗ ", "██╔══██╗", "██████╔╝", "██╔═══╝ ", "██║     ", "╚═╝     "),
    "Y": (
        "██╗   ██╗",
        "╚██╗ ██╔╝",
        " ╚████╔╝ ",
        "  ╚██╔╝  ",
        "   ██║   ",
        "   ╚═╝   ",
    ),
}

WORD = "RECOVERPY"
WORDMARK = "RecoverPy"
TAGLINE = "Dig deleted text back out of raw disks and disk images"

ART: tuple[str, ...] = tuple(
    "".join(_GLYPHS[letter][row] for letter in WORD) for row in range(6)
)
ART_WIDTH = max(len(line) for line in ART)

# Below these terminal dimensions the big ASCII art falls back to a wordmark.
MIN_ART_WIDTH = 90
MIN_ART_HEIGHT = 34

_FPS = 20
_SPEED = 0.009  # Gradient phase advance per frame.
_SHADOW_ALPHA = 0.45

# Intro: the logo is "recovered" from noise, left to right, like data on disk.
_REVEAL_FRAMES = 18
_NOISE = "░▒▓"
_NOISE_WINDOW = 0.22  # Fraction of the reveal during which a cell shows noise.

# Shimmer: a soft highlight sweeps across the logo every few seconds.
_SHIMMER_EVERY = 110  # frames
_SHIMMER_FRAMES = 26
_SHIMMER_WIDTH = 7.0
_SHIMMER_STRENGTH = 0.55

# Hex stream: a faint line of raw bytes scrolling under the tagline.
_HEX_STEP_FRAMES = 2
_HEX_FADE = 14
_HEX_ALPHA = 0.38
_WHITE = Color(255, 255, 255)


def _ping_pong(value: float) -> float:
    """Map any float onto a triangle wave in [0, 1] (no seam when wrapping)."""
    value %= 2.0
    return 2.0 - value if value > 1.0 else value


def _noise(x: int, y: int) -> float:
    """Deterministic pseudo-random value in [0, 1) for a cell."""
    seed = (x * 374761393 + y * 668265263) & 0xFFFFFFFF
    seed = ((seed ^ (seed >> 13)) * 1274126177) & 0xFFFFFFFF
    return (seed & 0xFFFF) / 0x10000


def _hex_byte(index: int) -> str:
    return f"{int(_noise(index, 7) * 256):02x}"


class Banner(Widget):
    """Brand banner: big gradient ASCII art, or a one-line wordmark when small."""

    DEFAULT_CSS = """
    Banner {
        width: 100%;
        height: auto;
        text-align: center;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    Banner > .banner--tagline {
        color: $foreground-muted;
        text-style: italic;
    }
    """

    COMPONENT_CLASSES: ClassVar[set[str]] = {"banner--tagline"}

    compact: reactive[bool] = reactive(False, layout=True)
    phase: reactive[float] = reactive(0.0, repaint=True, layout=False)

    def __init__(
        self,
        *,
        name: str | None = None,
        id: str | None = None,
        classes: str | None = None,
    ) -> None:
        super().__init__(name=name, id=id, classes=classes)
        self._gradient: Gradient = brand_gradient(quality=64)
        self._timer: Timer | None = None
        self._frame = 0

    # ---------------------------------------------------------------- lifecycle
    def on_mount(self) -> None:
        if self.app.animation_level == "none":
            self._frame = _REVEAL_FRAMES  # No intro: show the logo at once.
        self._timer = self.set_interval(1 / _FPS, self._advance, pause=True)
        self.resume_animation()

    def resume_animation(self) -> None:
        """Start sliding the gradient, unless animations are disabled."""
        if self._timer is None:
            return
        if self.app.animation_level == "none":
            self._timer.pause()
            return
        self._timer.resume()

    def pause_animation(self) -> None:
        if self._timer is not None:
            self._timer.pause()

    def _advance(self) -> None:
        if self.app.animation_level == "none":
            self._frame = max(self._frame, _REVEAL_FRAMES)
            self.pause_animation()
            self.refresh()
            return
        self._frame += 1
        self.phase = (self.phase + _SPEED) % 2.0

    # ---------------------------------------------------------------- sizing
    def update_layout_for(self, width: int, height: int) -> None:
        """Pick big art or wordmark depending on the available terminal size."""
        self.compact = width < MIN_ART_WIDTH or height < MIN_ART_HEIGHT

    def watch_compact(self, compact: bool) -> None:
        self.set_class(compact, "-compact")

    def get_content_height(self, container: Size, viewport: Size, width: int) -> int:
        return 1 if self.compact else len(ART) + 2

    # ---------------------------------------------------------------- rendering
    def _color_at(self, x: int, y: int, span: int) -> Color:
        position = _ping_pong(x / max(span, 1) + y * 0.04 + self.phase)
        return self._gradient.get_color(position)

    def _tagline(self) -> Content:
        return Content.styled(TAGLINE, self.get_visual_style("banner--tagline"))

    def _render_wordmark(self) -> Content:
        span = len(WORDMARK) + 2
        parts: list[tuple[str, Style]] = [
            ("◆ ", Style(foreground=self._color_at(0, 0, span), bold=True))
        ]
        for x, char in enumerate(WORDMARK):
            parts.append(
                (char, Style(foreground=self._color_at(x + 2, 0, span), bold=True))
            )
        return Content.assemble(*parts, "  ", self._tagline())

    @property
    def _reveal(self) -> float:
        return min(1.0, self._frame / _REVEAL_FRAMES)

    def _shimmer_center(self) -> float | None:
        """Column of the shimmer highlight for this frame, or None when idle."""
        if self._frame < _REVEAL_FRAMES:
            return None
        cycle = (self._frame - _REVEAL_FRAMES) % _SHIMMER_EVERY
        if cycle >= _SHIMMER_FRAMES:
            return None
        travel = ART_WIDTH + 2 * _SHIMMER_WIDTH
        return -_SHIMMER_WIDTH + travel * cycle / _SHIMMER_FRAMES

    def _art_cell(
        self, x: int, y: int, char: str, shimmer: float | None, shine: Color, strength: float
    ) -> str | tuple[str, Style]:
        progress = self._reveal * (1.0 + _NOISE_WINDOW)
        threshold = (x / ART_WIDTH) * 0.75 + _noise(x, y) * 0.25
        if progress < threshold:
            return " "
        color = self._color_at(x, y, ART_WIDTH)
        if progress < threshold + _NOISE_WINDOW:
            # Not recovered yet: flickering noise where the letter will appear.
            glyph = _NOISE[int(_noise(x + self._frame, y) * len(_NOISE))]
            return (glyph, Style(foreground=color.with_alpha(0.55)))
        if shimmer is not None:
            falloff = 1.0 - abs(x + y * 1.5 - shimmer) / _SHIMMER_WIDTH
            if falloff > 0:
                color = color.blend(shine, falloff * strength)
        if char != "█":  # Box-drawing "shadow" strokes are dimmer.
            color = color.with_alpha(_SHADOW_ALPHA)
        return (char, Style(foreground=color))

    def _hex_stream(self) -> Content:
        """A faint line of raw bytes scrolling left, faded at both ends."""
        theme = self.app.current_theme
        base = Color.parse(theme.primary if theme else "#22D3EE")
        offset = self._frame // _HEX_STEP_FRAMES
        parts: list[str | tuple[str, Style]] = []
        for i in range(ART_WIDTH):
            position = i + offset
            within = position % 3
            if within == 2:
                parts.append(" ")
                continue
            char = _hex_byte(position // 3)[within]
            edge = min(i, ART_WIDTH - 1 - i) / _HEX_FADE
            alpha = _HEX_ALPHA * min(1.0, edge) * self._reveal
            if alpha < 0.03:  # A 0-alpha color would fall back to full foreground.
                parts.append(" ")
                continue
            parts.append((char, Style(foreground=base.with_alpha(alpha))))
        return Content.assemble(*parts)

    def _render_art(self) -> Content:
        theme = self.app.current_theme
        dark = theme.dark if theme else True
        shine = _WHITE if dark else Color(15, 23, 42)
        strength = _SHIMMER_STRENGTH if dark else 0.3
        shimmer = self._shimmer_center()
        lines: list[Content] = []
        for y, line in enumerate(ART):
            parts = [
                char if char == " " else self._art_cell(x, y, char, shimmer, shine, strength)
                for x, char in enumerate(line)
            ]
            lines.append(Content.assemble(*parts).simplify())
        lines.append(self._tagline())
        lines.append(self._hex_stream())
        return Content("\n").join(lines)

    def render(self) -> Content:
        return self._render_wordmark() if self.compact else self._render_art()
