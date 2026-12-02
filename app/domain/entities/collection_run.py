"""Collection run history."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.domain.entities.enums import RunStatus


@dataclass
class CollectionRun:
    source_id: int
    trigger: str
    started_at: datetime
    id: int | None = None
    finished_at: datetime | None = None
    status: RunStatus = RunStatus.SUCCESS
    items_fetched: int = 0
    items_new: int = 0
    error_message: str | None = None
