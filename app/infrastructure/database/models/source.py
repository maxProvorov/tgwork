"""ORM model for the ``sources`` table."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.entities import Source, ensure_utc, utcnow
from app.infrastructure.database.models.base import Base
from app.infrastructure.database.models.common import enum_value, parse_job_type, parse_source_type


class SourceModel(Base):
    """Configured collection source."""

    __tablename__ = "sources"
    __table_args__ = (
        UniqueConstraint(
            "source_type",
            "identifier",
            name="uq_sources_source_type_identifier",
        ),
        Index("ix_sources_is_active", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    identifier: Mapped[str] = mapped_column(String(500), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_processed_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    job_type: Mapped[str] = mapped_column(String(16), nullable=False, default="vacancy")
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def to_entity(self) -> Source:
        return Source(
            id=self.id,
            name=self.name,
            source_type=parse_source_type(self.source_type),
            identifier=self.identifier,
            is_active=self.is_active,
            last_processed_id=self.last_processed_id,
            last_checked_at=ensure_utc(self.last_checked_at),
            created_at=ensure_utc(self.created_at),
            updated_at=ensure_utc(self.updated_at),
            job_type=parse_job_type(self.job_type),
            config=dict(self.config or {}),
            last_error=self.last_error,
            error_count=self.error_count,
        )

    @classmethod
    def from_entity(cls, source: Source) -> SourceModel:
        now = utcnow()
        return cls(
            id=source.id,
            name=source.name,
            source_type=enum_value(source.source_type),
            identifier=source.identifier,
            is_active=source.is_active,
            last_processed_id=source.last_processed_id,
            last_checked_at=ensure_utc(source.last_checked_at),
            job_type=enum_value(source.job_type),
            config=dict(source.config or {}),
            last_error=source.last_error,
            error_count=source.error_count,
            created_at=ensure_utc(source.created_at) or now,
            updated_at=ensure_utc(source.updated_at) or now,
        )
