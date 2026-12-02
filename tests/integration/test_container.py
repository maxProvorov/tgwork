"""Integration tests for the composition root.

Only local resources are used: a temporary SQLite file, a dummy bot token and
no Telegram credentials.  Nothing here starts polling or touches the network.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from sqlalchemy import inspect as sqlalchemy_inspect

from app.application.use_cases import (
    CollectionService,
    JobService,
    KeywordService,
    SettingsService,
    SourceService,
    StatsService,
)
from app.bot.notifier import BotNotifier
from app.bot.services import BotServices
from app.core.config import RuntimeConfigError, Settings
from app.core.container import AppContainer
from app.core.scheduler import CollectionScheduler
from app.domain.entities import Source, SourceType
from app.infrastructure.database.database import Database
from app.infrastructure.sources.registry import SourceRegistryImpl

EXPECTED_TABLES = {
    "sources",
    "jobs",
    "keyword_groups",
    "keywords",
    "keyword_group_sources",
    "app_settings",
    "collection_runs",
}


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "bot_token": "123456:TEST",
        "owner_user_id": 42,
        "telegram_api_id": None,
        "telegram_api_hash": None,
        "telegram_session_name": str(tmp_path / "sessions" / "telegram"),
        "database_url": f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        "data_dir": tmp_path,
        "sessions_dir": tmp_path / "sessions",
        "log_file": None,
        "timezone": "UTC",
    }
    values.update(overrides)
    return Settings(**values)


async def test_create_wires_every_component_without_network(tmp_path: Path):
    settings = _settings(tmp_path)

    container = await AppContainer.create(settings)
    try:
        assert container.settings is settings
        assert container.started is False
        assert (tmp_path / "test.db").exists()

        assert isinstance(container.database, Database)
        assert container.database.database_url == settings.resolved_database_url
        assert isinstance(container.http, httpx.AsyncClient)

        # No MTProto credentials: Telegram is disabled, external sources work.
        assert container.telegram is None
        assert isinstance(container.registry, SourceRegistryImpl)
        assert container.registry.has(SourceType.REMOTEOK)
        assert container.registry.has(SourceType.RSS)
        assert not container.registry.has(SourceType.TELEGRAM)

        assert isinstance(container.notifier, BotNotifier)
        assert container.notifier.chat_id == 42

        assert isinstance(container.services, BotServices)
        assert container.services.env is settings
        assert container.services.telegram is None
        assert isinstance(container.services.sources, SourceService)
        assert isinstance(container.services.keywords, KeywordService)
        assert isinstance(container.services.jobs, JobService)
        assert isinstance(container.services.stats, StatsService)
        assert isinstance(container.services.app_settings, SettingsService)
        assert isinstance(container.services.collection, CollectionService)
        assert container.services.notifier is container.notifier
        assert container.services.scheduler is container.scheduler

        assert isinstance(container.bot, Bot)
        assert container.bot.id == 123456
        assert container.bot.default.parse_mode == ParseMode.HTML
        assert isinstance(container.dispatcher, Dispatcher)
        assert container.dispatcher["services"] is container.services

        assert isinstance(container.scheduler, CollectionScheduler)
        assert container.scheduler.is_paused is True
        assert container.scheduler.next_run_time is None

        async with container.database.engine.connect() as connection:
            tables = await connection.run_sync(
                lambda sync_connection: sqlalchemy_inspect(
                    sync_connection
                ).get_table_names()
            )
        assert EXPECTED_TABLES.issubset(set(tables))
    finally:
        await container.stop()

    # A second shutdown must be safe (idempotent cleanup).
    await container.stop()
    assert container.started is False


async def test_start_is_idempotent_and_stop_is_safe(tmp_path: Path):
    settings = _settings(tmp_path)
    container = await AppContainer.create(settings)

    try:
        await container.start()
        assert container.started is True
        assert container.scheduler.is_paused is False
        assert container.scheduler.next_run_time is not None

        await container.start()
        assert container.started is True
        assert container.scheduler.next_run_time is not None
    finally:
        await container.stop()

    assert container.started is False
    assert container.scheduler.next_run_time is None


async def test_start_records_failure_for_unsupported_source(tmp_path: Path):
    settings = _settings(tmp_path)
    container = await AppContainer.create(settings)

    try:
        async with container.database.uow() as uow:
            await uow.sources.add(
                Source(
                    name="Telegram chat",
                    source_type=SourceType.TELEGRAM,
                    identifier="@example",
                )
            )
            await uow.commit()

        # Telegram is not configured, so startup must record the problem and
        # continue instead of failing.
        await container.start()

        async with container.database.uow() as uow:
            sources = await uow.sources.list()

        assert len(sources) == 1
        assert sources[0].last_error is not None
        assert "Telegram" in sources[0].last_error
        assert sources[0].error_count == 1
        assert container.started is True
    finally:
        await container.stop()


async def test_scheduler_summary_callback_reports_only_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    settings = _settings(tmp_path)
    container = await AppContainer.create(settings)

    sent: list[str] = []

    async def fake_notify_text(text: str) -> bool:
        sent.append(text)
        return True

    monkeypatch.setattr(container.notifier, "notify_text", fake_notify_text)

    try:
        await container.start()

        # A successful run without sources produces no owner message.
        await container.scheduler._scheduled_run()
        assert sent == []

        # A source without an adapter produces a failure summary with a
        # warning prefix; no network is involved.
        async with container.database.uow() as uow:
            await uow.sources.add(
                Source(
                    name="Broken Telegram chat",
                    source_type=SourceType.TELEGRAM,
                    identifier="@broken",
                )
            )
            await uow.commit()

        await container.scheduler._scheduled_run()

        assert len(sent) == 1
        assert sent[0].startswith("⚠️")
        assert "Broken Telegram chat" in sent[0]
    finally:
        await container.stop()


async def test_scheduler_failure_summary_respects_notifications_toggle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    settings = _settings(tmp_path)
    container = await AppContainer.create(settings)

    sent: list[str] = []

    async def fake_notify_text(text: str) -> bool:
        sent.append(text)
        return True

    monkeypatch.setattr(container.notifier, "notify_text", fake_notify_text)

    try:
        await container.services.app_settings.set_notifications(False)
        async with container.database.uow() as uow:
            await uow.sources.add(
                Source(
                    name="Broken Telegram chat",
                    source_type=SourceType.TELEGRAM,
                    identifier="@broken",
                )
            )
            await uow.commit()

        await container.start()
        await container.scheduler._scheduled_run()

        assert sent == []
    finally:
        await container.stop()


async def test_create_registers_telegram_adapter_when_credentials_present(
    tmp_path: Path,
):
    settings = _settings(
        tmp_path,
        telegram_api_id=12345,
        telegram_api_hash="0123456789abcdef0123456789abcdef",
    )

    container = await AppContainer.create(settings)
    try:
        assert container.telegram is not None
        assert container.services.telegram is container.telegram
        assert container.registry.has(SourceType.TELEGRAM)
    finally:
        await container.stop()


@pytest.mark.parametrize(
    ("bot_token", "owner_user_id"),
    [(None, 42), ("123456:TEST", None)],
)
async def test_create_requires_bot_credentials(
    tmp_path: Path, bot_token: str | None, owner_user_id: int | None
):
    settings = _settings(
        tmp_path, bot_token=bot_token, owner_user_id=owner_user_id
    )

    with pytest.raises(RuntimeConfigError):
        await AppContainer.create(settings)

    # The database is not created before the credentials are validated.
    assert not (tmp_path / "test.db").exists()
