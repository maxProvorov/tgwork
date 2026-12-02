"""ORM models for keyword groups, keywords and their M:N source links."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.entities import Keyword, KeywordGroup, ensure_utc, utcnow
from app.infrastructure.database.models.base import Base
from app.infrastructure.database.models.common import enum_value, parse_match_type


class KeywordGroupModel(Base):
    """Named set of include/exclude keywords."""

    __tablename__ = "keyword_groups"
    __table_args__ = (UniqueConstraint("name", name="uq_keyword_groups_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def to_entity(self, source_ids: Sequence[int] | None = None) -> KeywordGroup:
        return KeywordGroup(
            id=self.id,
            name=self.name,
            is_active=self.is_active,
            created_at=ensure_utc(self.created_at),
            updated_at=ensure_utc(self.updated_at),
            source_ids=list(source_ids or []),
        )

    @classmethod
    def from_entity(cls, group: KeywordGroup) -> KeywordGroupModel:
        now = utcnow()
        return cls(
            id=group.id,
            name=group.name,
            is_active=group.is_active,
            created_at=ensure_utc(group.created_at) or now,
            updated_at=ensure_utc(group.updated_at) or now,
        )


class KeywordModel(Base):
    """A single include or exclude keyword."""

    __tablename__ = "keywords"
    __table_args__ = (
        UniqueConstraint(
            "group_id",
            "value",
            "is_excluded",
            name="uq_keywords_group_value_excluded",
        ),
        Index("ix_keywords_group_id", "group_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey(
            "keyword_groups.id",
            ondelete="CASCADE",
            name="fk_keywords_keyword_group",
        ),
        nullable=False,
    )
    value: Mapped[str] = mapped_column(String(200), nullable=False)
    match_type: Mapped[str] = mapped_column(String(16), nullable=False, default="word")
    is_excluded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def to_entity(self) -> Keyword:
        return Keyword(
            id=self.id,
            group_id=self.group_id,
            value=self.value,
            match_type=parse_match_type(self.match_type),
            is_excluded=self.is_excluded,
            is_active=self.is_active,
            created_at=ensure_utc(self.created_at),
        )

    @classmethod
    def from_entity(cls, keyword: Keyword) -> KeywordModel:
        return cls(
            id=keyword.id,
            group_id=keyword.group_id,
            value=keyword.value,
            match_type=enum_value(keyword.match_type),
            is_excluded=keyword.is_excluded,
            is_active=keyword.is_active,
            created_at=ensure_utc(keyword.created_at) or utcnow(),
        )


class KeywordGroupSourceModel(Base):
    """M:N link between a keyword group and a source.

    An empty set of links means the group applies to every source.
    """

    __tablename__ = "keyword_group_sources"

    group_id: Mapped[int] = mapped_column(
        ForeignKey(
            "keyword_groups.id",
            ondelete="CASCADE",
            name="fk_keyword_group_sources_group",
        ),
        primary_key=True,
    )
    source_id: Mapped[int] = mapped_column(
        ForeignKey(
            "sources.id",
            ondelete="CASCADE",
            name="fk_keyword_group_sources_source",
        ),
        primary_key=True,
    )
