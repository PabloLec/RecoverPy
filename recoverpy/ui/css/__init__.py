"""CSS asset discovery utilities used by the Textual app."""

from pathlib import Path


def get_css() -> list[Path]:
    css_dir = Path(__file__).resolve().parent
    css_files = list(css_dir.glob("*.css"))
    tcss_files = list(css_dir.glob("*.tcss"))
    return sorted(css_files + tcss_files)
