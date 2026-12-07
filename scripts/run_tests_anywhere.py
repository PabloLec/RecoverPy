"""Run the pytest suite on non-Linux dev machines by stubbing Linux-only modules.

Usage: uv run python scripts/run_tests_anywhere.py [pytest args...]
CI (Linux) keeps using `uv run pytest` directly.
"""

import os
import sys
from unittest.mock import MagicMock

if not hasattr(os, "geteuid"):
    os.geteuid = lambda: 0  # type: ignore[attr-defined]
for _module in ("fcntl",):
    try:
        __import__(_module)
    except ModuleNotFoundError:
        sys.modules[_module] = MagicMock()

import pytest  # noqa: E402

sys.exit(pytest.main(sys.argv[1:] or ["-q", "-p", "no:cacheprovider"]))
