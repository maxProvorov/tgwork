"""ORM model for the ``collection_runs`` history table."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.entities import CollectionRun, ensure_utc, utcnow
from app.infrastructure.database.models.base import Base
from app.infrastructure.database.models.common import enum_value, parse_run_status


class CollectionRunModel(Base):
    """Result of one collection attempt for one source."""

    __tablename__ = "collection_runs"
    __table_args__ = (
        Index(
            "ix_collection_runs_source_started_at",
            "source_id",
            "started_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey(
            "sources.id",
            ondelete="CASCADE",
            name="fk_collection_runs_source",
        ),
        nullable=False,
    )
    trigger: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="success")
    items_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_new: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_entity(self) -> CollectionRun:
        started_at = ensure_utc(self.started_at) or utcnow()
        return CollectionRun(
            id=self.id,
            source_id=self.source_id,
            trigger=self.trigger,
            started_at=started_at,
            finished_at=ensure_utc(self.finished_at),
            status=parse_run_status(self.status),
            items_fetched=self.items_fetched,
            items_new=self.items_new,
            error_message=self.error_message,
        )

    @classmethod
    def from_entity(cls, run: CollectionRun) -> CollectionRunModel:
        return cls(
            id=run.id,
            source_id=run.source_id,
            trigger=enum_value(run.trigger),
            started_at=ensure_utc(run.started_at) or utcnow(),
            finished_at=ensure_utc(run.finished_at),
            status=enum_value(run.status),
            items_fetched=run.items_fetched,
            items_new=run.items_new,
            error_message=run.error_message,
        )
