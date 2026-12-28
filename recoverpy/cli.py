"""Command-line entry point.

Arguments are parsed before anything heavy is imported: `--help`, `--version`
and argument errors never load Textual, a native backend or touch a source.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from importlib import metadata

MIN_PYTHON = (3, 11)


def _version() -> str:
    try:
        return metadata.version("recoverpy")
    except metadata.PackageNotFoundError:
        return "unknown"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="recoverpy",
        description="Search raw disks, partitions and disk images for lost text.",
    )
    parser.add_argument(
        "-d",
        "--debug",
        action="store_true",
        help="print a redacted technical log on exit (kept in memory, never written to disk)",
    )
    parser.add_argument(
        "--source",
        metavar="PATH",
        help="disk image to search, or path of a device on Linux and macOS (nothing is read until you start)",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {_version()}"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run RecoverPy and return the process exit code."""
    if sys.version_info < MIN_PYTHON:
        print("RecoverPy requires Python 3.11 or newer.", file=sys.stderr)
        return 2
    args = build_parser().parse_args(argv)

    from recoverpy import bootstrap

    return bootstrap.launch(debug=args.debug, source=args.source)


if __name__ == "__main__":
    raise SystemExit(main())
