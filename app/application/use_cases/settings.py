"""Application settings use cases."""

from __future__ import annotations

from typing import Callable

from app.domain.entities import AppSettings, utcnow
from app.domain.errors import ValidationError
from app.domain.interfaces import UnitOfWork

_MIN_INTERVAL = 5
_MAX_INTERVAL = 1440


class SettingsService:
    """Reads and updates the singleton application settings row."""

    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        *,
        default_interval_minutes: int = 30,
    ) -> None:
        if not _MIN_INTERVAL <= default_interval_minutes <= _MAX_INTERVAL:
            raise ValueError(
                f"default_interval_minutes must be between "
                f"{_MIN_INTERVAL} and {_MAX_INTERVAL}"
            )
        self._uow_factory = uow_factory
        self._default_interval_minutes = default_interval_minutes

    async def get(self) -> AppSettings:
        async with self._uow_factory() as uow:
            return await self._load(uow)

    async def set_interval(self, minutes: int) -> AppSettings:
        if (
            isinstance(minutes, bool)
            or not isinstance(minutes, int)
            or not _MIN_INTERVAL <= minutes <= _MAX_INTERVAL
        ):
            raise ValidationError(
                f"Interval must be an integer between {_MIN_INTERVAL} "
                f"and {_MAX_INTERVAL} minutes"
            )

        def apply(settings: AppSettings) -> None:
            settings.interval_minutes = minutes

        return await self._update(apply)

    async def set_notifications(self, enabled: bool) -> AppSettings:
        def apply(settings: AppSettings) -> None:
            settings.notifications_enabled = bool(enabled)

        return await self._update(apply)

    async def set_collection(self, enabled: bool) -> AppSettings:
        def apply(settings: AppSettings) -> None:
            settings.collection_enabled = bool(enabled)

        return await self._update(apply)

    async def set_notification_chat(self, chat_id: int | None) -> AppSettings:
        if chat_id is not None and (
            isinstance(chat_id, bool) or not isinstance(chat_id, int)
        ):
            raise ValidationError("Notification chat id must be an integer or None")

        def apply(settings: AppSettings) -> None:
            settings.notification_chat_id = chat_id

        return await self._update(apply)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    async def _load(self, uow: UnitOfWork) -> AppSettings:
        settings = await uow.settings.get()
        if settings is None:  # defensive: the repository creates the row
            settings = AppSettings(
                interval_minutes=self._default_interval_minutes
            )
        return settings

    async def _update(self, apply: Callable[[AppSettings], None]) -> AppSettings:
        async with self._uow_factory() as uow:
            settings = await self._load(uow)
            apply(settings)
            settings.updated_at = utcnow()
            updated = await uow.settings.update(settings)
            await uow.commit()
            return updated
