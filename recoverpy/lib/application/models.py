"""Immutable application-level models shared with the presentation layer."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EnvironmentAdvice:
    """Informative facts about the runtime environment, computed at bootstrap.

    `elevated` is a UX hint only (None when it cannot be determined): access
    to each source is decided by actually opening it, never by this flag.
    """

    platform: str
    raw_devices_supported: bool
    elevated: bool | None
