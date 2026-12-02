"""SQLAlchemy implementation of ``SettingsRepository``."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

from app.domain.entities import AppSettings, utcnow
from app.infrastructure.database.models.settings import SETTINGS_ID, AppSettingsModel
from app.infrastructure.database.repositories.base import SqlAlchemyRepository


class SqlAlchemySettingsRepository(SqlAlchemyRepository):
    """Singleton settings row.

    ``get()`` returns built-in defaults when the row does not exist yet without
    writing it; the row is created by the first ``update()``.  This keeps read
    paths (statistics, collection) free of unexpected writes.
    """

    async def get(self) -> AppSettings:
        model = await self._session.get(AppSettingsModel, SETTINGS_ID)
        if model is None:
            model = await self._create_defaults()
        return model.to_entity()

    async def update(self, settings: AppSettings) -> AppSettings:
        model = await self._session.get(AppSettingsModel, SETTINGS_ID)
        if model is None:
            model = AppSettingsModel(id=SETTINGS_ID)
            self._session.add(model)
        model.interval_minutes = settings.interval_minutes
        model.notifications_enabled = settings.notifications_enabled
        model.collection_enabled = settings.collection_enabled
        model.notification_chat_id = settings.notification_chat_id
        model.updated_at = utcnow()
        await self._session.flush()
        return model.to_entity()

    async def _create_defaults(self) -> AppSettingsModel:
        defaults = AppSettings()
        model = AppSettingsModel.from_entity(defaults)
        try:
            async with self._session.begin_nested():
                self._session.add(model)
                await self._session.flush()
        except IntegrityError:
            # Another session created the singleton between SELECT and INSERT.
            existing = await self._session.get(AppSettingsModel, SETTINGS_ID)
            if existing is None:  # pragma: no cover - only on a broken schema
                raise
            model = existing
        return model
