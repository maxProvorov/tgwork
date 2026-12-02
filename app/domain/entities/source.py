"""Source entity."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.domain.entities.enums import JobType, SourceType


@dataclass
class Source:
    """A configured place to collect offers from.

    ``identifier`` is adapter specific: a Telegram username/link/ID, an RSS
    feed URL, or a fixed identifier for API sources.  ``last_processed_id``
    is an opaque cursor owned by the adapter (the highest Telegram message ID,
    a publication timestamp, ...).  ``config`` holds adapter options without
    requiring schema changes for every integration.
    """

    name: str
    source_type: SourceType
    identifier: str
    id: int | None = None
    is_active: bool = True
    last_processed_id: str | None = None
    last_checked_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    job_type: JobType = JobType.VACANCY
    config: dict[str, Any] = field(default_factory=dict)
    last_error: str | None = None
    error_count: int = 0
