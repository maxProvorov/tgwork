"""Job (vacancy or freelance order) entity."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.domain.entities.enums import JobStatus, JobType


@dataclass
class Job:
    """A collected offer.

    ``external_id`` is the adapter's stable identifier when one exists
    (Telegram message ID, feed GUID, Remote OK job ID).  ``content_hash`` is
    always populated and is used as a second deduplication key.
    """

    source_id: int
    title: str
    description: str
    content_hash: str
    id: int | None = None
    external_id: str | None = None
    url: str | None = None
    published_at: datetime | None = None
    collected_at: datetime | None = None
    status: JobStatus = JobStatus.NEW
    job_type: JobType = JobType.VACANCY
    matched_keywords: list[str] = field(default_factory=list)
    is_notified: bool = False
    created_at: datetime | None = None
