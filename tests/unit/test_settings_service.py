"""Unit tests for SettingsService using in-memory fakes."""

from __future__ import annotations

import pytest

from app.application.use_cases.settings import SettingsService
from app.domain.entities import AppSettings
from app.domain.errors import ValidationError
from tests.unit.fakes import FakeUnitOfWorkFactory, InMemoryStore


def build(
    store: InMemoryStore, *, default_interval_minutes: int = 30
) -> SettingsService:
    return SettingsService(
        FakeUnitOfWorkFactory(store),
        default_interval_minutes=default_interval_minutes,
    )


async def test_get_returns_defaults_when_no_row_exists():
    store = InMemoryStore()
    service = build(store)

    settings = await service.get()

    assert settings.interval_minutes == 30
    assert settings.notifications_enabled is True
    assert settings.collection_enabled is True
    assert settings.notification_chat_id is None


async def test_get_uses_configured_default_interval():
    store = InMemoryStore()
    service = build(store, default_interval_minutes=15)

    settings = await service.get()

    assert settings.interval_minutes == 15


async def test_get_returns_persisted_settings():
    store = InMemoryStore()
    store.settings = AppSettings(
        interval_minutes=60,
        notifications_enabled=False,
        collection_enabled=False,
        notification_chat_id=123,
    )
    service = build(store)

    settings = await service.get()

    assert settings.interval_minutes == 60
    assert settings.notifications_enabled is False
    assert settings.collection_enabled is False
    assert settings.notification_chat_id == 123


@pytest.mark.parametrize("minutes", [5, 30, 1440])
async def test_set_interval_accepts_valid_values(minutes: int):
    store = InMemoryStore()
    service = build(store)

    updated = await service.set_interval(minutes)

    assert updated.interval_minutes == minutes
    assert updated.updated_at is not None
    assert updated.updated_at.tzinfo is not None
    assert store.state.settings.interval_minutes == minutes


@pytest.mark.parametrize("minutes", [0, 4, 1441, -30, "30", 30.0, True])
async def test_set_interval_rejects_invalid_values(minutes):
    store = InMemoryStore()
    service = build(store)

    with pytest.raises(ValidationError):
        await service.set_interval(minutes)
    assert store.state.settings is None


async def test_set_notifications():
    store = InMemoryStore()
    store.settings = AppSettings(interval_minutes=45)
    service = build(store)

    updated = await service.set_notifications(False)

    assert updated.notifications_enabled is False
    assert updated.interval_minutes == 45
    assert store.state.settings.notifications_enabled is False

    updated = await service.set_notifications(True)
    assert updated.notifications_enabled is True


async def test_set_collection():
    store = InMemoryStore()
    service = build(store)

    updated = await service.set_collection(False)

    assert updated.collection_enabled is False
    assert updated.updated_at is not None
    assert store.state.settings.collection_enabled is False

    updated = await service.set_collection(True)
    assert updated.collection_enabled is True


async def test_set_notification_chat():
    store = InMemoryStore()
    service = build(store)

    updated = await service.set_notification_chat(987654321)
    assert updated.notification_chat_id == 987654321
    assert store.state.settings.notification_chat_id == 987654321

    updated = await service.set_notification_chat(None)
    assert updated.notification_chat_id is None
    assert store.state.settings.notification_chat_id is None


@pytest.mark.parametrize("chat_id", ["123", 1.5, True])
async def test_set_notification_chat_rejects_invalid_values(chat_id):
    store = InMemoryStore()
    service = build(store)

    with pytest.raises(ValidationError):
        await service.set_notification_chat(chat_id)


async def test_updates_preserve_other_fields_and_are_visible_via_get():
    store = InMemoryStore()
    service = build(store)
    await service.set_interval(60)
    await service.set_notifications(False)
    await service.set_collection(False)
    await service.set_notification_chat(42)

    settings = await service.get()

    assert settings.interval_minutes == 60
    assert settings.notifications_enabled is False
    assert settings.collection_enabled is False
    assert settings.notification_chat_id == 42


def test_constructor_validates_default_interval():
    store = InMemoryStore()

    with pytest.raises(ValueError):
        build(store, default_interval_minutes=1)
