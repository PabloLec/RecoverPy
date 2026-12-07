"""RecoverPy visual identity: custom Textual themes and shared gradients."""

from textual.color import Gradient
from textual.theme import Theme

RECOVERPY_DARK = Theme(
    name="recoverpy",
    primary="#22D3EE",  # cyan: "light in the dark", data being recovered
    secondary="#A78BFA",  # violet
    accent="#F472B6",  # pink highlight for focus / wow moments
    warning="#FBBF24",
    error="#F87171",
    success="#34D399",
    foreground="#E2E8F0",
    background="#0B1020",
    surface="#121A2E",
    panel="#1A2440",
    dark=True,
    variables={
        # No reverse-video anywhere: it is what makes TUIs look dated.
        "button-focus-text-style": "bold",
        "block-cursor-text-style": "bold",
        "footer-key-foreground": "#22D3EE",
        "input-selection-background": "#22D3EE 35%",
        "border": "#2B3A5C",
        "border-blurred": "#1F2A44",
    },
)

RECOVERPY_LIGHT = Theme(
    name="recoverpy-light",
    primary="#0E7490",
    secondary="#6D28D9",
    accent="#DB2777",
    warning="#B45309",
    error="#DC2626",
    success="#059669",
    foreground="#0F172A",
    background="#F8FAFC",
    surface="#EEF2F7",
    panel="#E2E8F0",
    dark=False,
    variables={
        "button-focus-text-style": "bold",
        "block-cursor-text-style": "bold",
        "footer-key-foreground": "#0E7490",
        "border": "#CBD5E1",
        "border-blurred": "#E2E8F0",
    },
)

THEMES = (RECOVERPY_DARK, RECOVERPY_LIGHT)
DEFAULT_THEME = RECOVERPY_DARK.name

# Brand gradient (cyan -> violet -> pink), reused by the banner and progress bars.
BRAND_COLORS = ("#22D3EE", "#818CF8", "#A78BFA", "#F472B6")


def brand_gradient(quality: int = 50) -> Gradient:
    """Return the brand gradient evenly spread over its color stops."""
    last = len(BRAND_COLORS) - 1
    return Gradient(
        *((index / last, color) for index, color in enumerate(BRAND_COLORS)),
        quality=quality,
    )
