"""RecoverPy visual identity: apricot letters among grey bytes.

The application finds lost text in raw bytes. Apricot is kept for what is found
or chosen, and for the action that leads to it. Problems are yellow or pink,
always with words.
"""

from textual.theme import Theme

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
    surface="#1D1916",
    panel="#2C2622",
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
