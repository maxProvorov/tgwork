"""Per-source date window for re-scanning historical messages.

The window is stored in ``Source.config`` so no schema migration is required:

* ``scan_since`` — ISO-8601 UTC timestamp, inclusive lower bound;
* ``scan_until`` — ISO-8601 UTC timestamp, inclusive upper bound.

The application filters items by this window; the Telegram adapter also uses
it to start reading from the requested date instead of the latest messages.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Mapping

from app.domain.entities import ensure_utc

SCAN_SINCE_KEY = "scan_since"
SCAN_UNTIL_KEY = "scan_until"


def parse_scan_bound(value: object) -> datetime | None:
    """Parse a configured bound; naive values are treated as UTC.

    Invalid values are ignored (the source simply scans without that bound)
    rather than breaking collection.  The bot validates user input before
    saving, so this path is mainly defensive.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return ensure_utc(value)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=timezone.utc)

    text = str(value).strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_scan_bound(value: datetime) -> str:
    return ensure_utc(value).isoformat() if value else ""


@dataclass(frozen=True)
class ScanWindow:
    since: datetime | None = None
    until: datetime | None = None

    @property
    def is_set(self) -> bool:
        return self.since is not None or self.until is not None

    def contains(self, value: datetime | None) -> bool:
        """Whether an item with this publication date is inside the window.

        Items without a date cannot be judged and are kept; deduplication and
        the normal cursor still protect against repeats.
        """
        if value is None:
            return True
        normalized = ensure_utc(value)
        if normalized is None:
            return True
        if self.since is not None and normalized < self.since:
            return False
        if self.until is not None and normalized > self.until:
            return False
        return True


def scan_window_from_config(config: Mapping[str, object] | None) -> ScanWindow:
    data = config or {}
    return ScanWindow(
        since=parse_scan_bound(data.get(SCAN_SINCE_KEY)),
        until=parse_scan_bound(data.get(SCAN_UNTIL_KEY)),
    )


__all__ = [
    "SCAN_SINCE_KEY",
    "SCAN_UNTIL_KEY",
    "ScanWindow",
    "format_scan_bound",
    "parse_scan_bound",
    "scan_window_from_config",
]
