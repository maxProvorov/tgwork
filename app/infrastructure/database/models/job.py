"""ORM model for the ``jobs`` table."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.entities import Job, ensure_utc, utcnow
from app.infrastructure.database.models.base import Base
from app.infrastructure.database.models.common import (
    enum_value,
    parse_job_status,
    parse_job_type,
)


class JobModel(Base):
    """A collected vacancy or freelance order."""

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "external_id",
            name="uq_jobs_source_external",
        ),
        UniqueConstraint("content_hash", name="uq_jobs_content_hash"),
        Index("ix_jobs_status_collected_at", "status", "collected_at"),
        Index("ix_jobs_source_id", "source_id"),
        Index("ix_jobs_published_at", "published_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE", name="fk_jobs_source"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="new")
    job_type: Mapped[str] = mapped_column(String(16), nullable=False, default="vacancy")
    matched_keywords: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    is_notified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def to_entity(self) -> Job:
        return Job(
            id=self.id,
            source_id=self.source_id,
            external_id=self.external_id,
            title=self.title,
            description=self.description,
            url=self.url,
            published_at=ensure_utc(self.published_at),
            collected_at=ensure_utc(self.collected_at) or utcnow(),
            content_hash=self.content_hash,
            status=parse_job_status(self.status),
            job_type=parse_job_type(self.job_type),
            matched_keywords=list(self.matched_keywords or []),
            is_notified=self.is_notified,
            created_at=ensure_utc(self.created_at),
        )

    @classmethod
    def from_entity(cls, job: Job) -> JobModel:
        now = utcnow()
        collected_at = ensure_utc(job.collected_at) or now
        return cls(
            id=job.id,
            source_id=job.source_id,
            external_id=job.external_id,
            title=job.title,
            description=job.description,
            url=job.url,
            published_at=ensure_utc(job.published_at),
            collected_at=collected_at,
            content_hash=job.content_hash,
            status=enum_value(job.status),
            job_type=enum_value(job.job_type),
            matched_keywords=list(job.matched_keywords or []),
            is_notified=job.is_notified,
            created_at=ensure_utc(job.created_at) or now,
        )
