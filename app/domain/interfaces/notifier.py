"""Notification interface (port)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.domain.entities import Job, JobType, SourceType


@dataclass
class JobNotification:
    """Everything a notifier needs to render a job card."""

    job: Job
    source_name: str
    source_type: SourceType
    job_type: JobType


@runtime_checkable
class Notifier(Protocol):
    async def notify_job(self, notification: JobNotification) -> bool:
        """Send a job card.  Return ``True`` when it was delivered."""

    async def notify_text(self, text: str) -> bool:
        """Send a plain text message to the owner."""
