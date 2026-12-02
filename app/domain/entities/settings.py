"""Global application settings entity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class AppSettings:
    interval_minutes: int = 30
    notifications_enabled: bool = True
    collection_enabled: bool = True
    notification_chat_id: int | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if not 5 <= self.interval_minutes <= 1440:
            raise ValueError("interval_minutes must be between 5 and 1440")
