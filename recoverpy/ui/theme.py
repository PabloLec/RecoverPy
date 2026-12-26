"""RecoverPy visual identity: apricot letters among grey bytes.

The application finds lost text in raw bytes. Apricot is kept for what is found
or chosen, and for the action that leads to it. Problems are yellow or pink,
always with words.
"""

from typing import Final

from textual.theme import Theme

# The scale of the interface, as style sheet variables ($gutter...). A cell is
# twice as high as wide: a gap of 1 line looks like a gap of 2 columns.
LAYOUT: Final[dict[str, str]] = {
    "frame-width": "140",  # beyond, lines are too long and buttons too far
    "home-width": "112",
    "form-width": "92",
    "gutter": "2",  # beside the page
    "gap": "1",  # between two parts, in lines
    "gap-x": "2",  # between two parts, in columns
    "inset-x": "3",  # inside a card, beside its content
    "control": "3",  # height of a button or a field
}

APRICOT = "#F79A5E"
INK = "#151210"
PAPER = "#F3ECE6"

# Variables of our own: `on-mark` is the text written over apricot, `mark-line`
# the apricot of thin things (text, lines) on the background.
RECOVERPY_DARK = Theme(
    name="recoverpy",
    primary=APRICOT,
    secondary="#ADA097",
    accent=APRICOT,
    warning="#E9CF74",
    error="#F2706A",
    success=APRICOT,
    foreground=PAPER,
    background=INK,
    surface="#221D1A",
    panel="#352D28",
    dark=True,
    variables={
        "border": "#524840",
        "block-cursor-text-style": "none",
        "input-selection-background": f"{APRICOT} 40%",
        "on-mark": INK,
        "mark-line": APRICOT,
    },
)

RECOVERPY_LIGHT = Theme(
    name="recoverpy-light",
    primary=APRICOT,
    secondary="#74685F",
    accent=APRICOT,
    warning="#7A6000",
    error="#B3262E",
    success="#A84B12",
    foreground=INK,
    background="#FAF6F2",
    surface="#F0E9E3",
    panel="#E5DCD4",
    dark=False,
    variables={
        "border": "#C2B6AB",
        "block-cursor-text-style": "none",
        "input-selection-background": f"{APRICOT} 60%",
        "on-mark": INK,
        "mark-line": "#A84B12",
    },
)

THEMES = (RECOVERPY_DARK, RECOVERPY_LIGHT)
DEFAULT_THEME = RECOVERPY_DARK.name
