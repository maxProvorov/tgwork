"""ORM model for the ``app_settings`` singleton table."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.entities import AppSettings, ensure_utc, utcnow
from app.infrastructure.database.models.base import Base

SETTINGS_ID = 1


class AppSettingsModel(Base):
    """Global settings, always stored in the row with ``id == 1``."""

    __tablename__ = "app_settings"
    __table_args__ = (
        CheckConstraint(
            "id = 1",
            name="ck_app_settings_singleton",
        ),
        CheckConstraint(
            "interval_minutes >= 5 AND interval_minutes <= 1440",
            name="ck_app_settings_interval_range",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=SETTINGS_ID)
    interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    notifications_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    collection_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    notification_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    def to_entity(self) -> AppSettings:
        return AppSettings(
            interval_minutes=self.interval_minutes,
            notifications_enabled=self.notifications_enabled,
            collection_enabled=self.collection_enabled,
            notification_chat_id=self.notification_chat_id,
            updated_at=ensure_utc(self.updated_at),
        )

    @classmethod
    def from_entity(cls, settings: AppSettings) -> AppSettingsModel:
        return cls(
            id=SETTINGS_ID,
            interval_minutes=settings.interval_minutes,
            notifications_enabled=settings.notifications_enabled,
            collection_enabled=settings.collection_enabled,
            notification_chat_id=settings.notification_chat_id,
            updated_at=ensure_utc(settings.updated_at) or utcnow(),
        )
