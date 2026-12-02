"""Handler/action tests without Telegram network access."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.storage.memory import MemoryStorage

from app.application.dto import CollectionSummary
from app.bot.actions import (
    BUSY_TEXT,
    GENERIC_ERROR,
    manual_run_blocked_reason,
    start_manual_collection,
)
from app.bot.app import create_bot_app
from app.bot.handlers.sources import _local_day_bounds, _parse_user_date
from app.bot.middlewares import OwnerOnlyMiddleware
from app.bot.notifier import BotNotifier
from app.bot.services import BotServices
from app.core.config import RuntimeConfigError, Settings
from app.domain.entities import Job, JobType, SourceType
from app.domain.errors import CollectionBusyError, SourceError, ValidationError
from app.domain.interfaces import JobNotification


class FakeCollection:
    def __init__(
        self,
        *,
        running: bool = False,
        summary: CollectionSummary | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.running = running
        self.summary = summary
        self.error = error
        self.triggers: list[str] = []

    @property
    def is_running(self) -> bool:
        return self.running

    async def collect_all(self, trigger: str = "manual") -> CollectionSummary:
        self.triggers.append(trigger)
        if self.error is not None:
            raise self.error
        assert self.summary is not None
        return self.summary


class FakeBot:
    def __init__(self) -> None:
        self.messages: list[dict] = []

    async def send_message(self, **kwargs):
        self.messages.append(kwargs)
        return SimpleNamespace(message_id=len(self.messages))


def make_summary() -> CollectionSummary:
    started = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    return CollectionSummary(
        trigger="manual",
        started_at=started,
        finished_at=started + timedelta(seconds=10),
        sources_total=2,
        sources_ok=2,
        items_fetched=7,
        items_new=3,
        notifications_sent=1,
    )


def make_services(**overrides) -> BotServices:
    values = {
        "env": Settings(owner_user_id=42),
        "sources": SimpleNamespace(),
        "keywords": SimpleNamespace(),
        "jobs": SimpleNamespace(),
        "app_settings": SimpleNamespace(),
        "stats": SimpleNamespace(),
        "collection": SimpleNamespace(),
        "scheduler": SimpleNamespace(),
        "notifier": SimpleNamespace(),
    }
    values.update(overrides)
    return BotServices(**values)


def test_parse_source_date_inputs_cover_common_formats() -> None:
    from datetime import date

    assert _parse_user_date("01.12.2026") == date(2026, 12, 1)
    assert _parse_user_date("2026-12-01") == date(2026, 12, 1)
    start, end = _local_day_bounds(date(2026, 12, 1))
    assert start < end
    assert start.utcoffset() is not None

    with pytest.raises(ValidationError):
        _parse_user_date("31/12/2026")


def test_manual_run_guard_reports_busy_collection() -> None:
    assert manual_run_blocked_reason(FakeCollection(running=False)) is None
    assert manual_run_blocked_reason(FakeCollection(running=True)) == BUSY_TEXT


@pytest.mark.asyncio
async def test_start_manual_collection_returns_none_when_busy() -> None:
    bot = FakeBot()
    collection = FakeCollection(running=True, summary=make_summary())

    task = start_manual_collection(collection=collection, bot=bot, chat_id=1)

    assert task is None
    assert collection.triggers == []
    assert bot.messages == []


@pytest.mark.asyncio
async def test_start_manual_collection_sends_summary_to_chat() -> None:
    bot = FakeBot()
    collection = FakeCollection(summary=make_summary())

    task = start_manual_collection(collection=collection, bot=bot, chat_id=777)

    assert task is not None
    await task
    assert collection.triggers == ["manual"]
    assert len(bot.messages) == 1
    message = bot.messages[0]
    assert message["chat_id"] == 777
    assert message["parse_mode"] == ParseMode.HTML
    assert "Сбор завершён" in message["text"]
    assert "Ручной" in message["text"]


@pytest.mark.asyncio
async def test_start_manual_collection_reports_domain_error() -> None:
    bot = FakeBot()
    collection = FakeCollection(error=SourceError("feed is down"))

    task = start_manual_collection(collection=collection, bot=bot, chat_id=1)
    assert task is not None
    await task

    assert len(bot.messages) == 1
    assert "Не удалось выполнить сбор" in bot.messages[0]["text"]
    assert "feed is down" in bot.messages[0]["text"]


@pytest.mark.asyncio
async def test_start_manual_collection_reports_race_busy_error() -> None:
    bot = FakeBot()
    collection = FakeCollection(error=CollectionBusyError("busy"))

    task = start_manual_collection(collection=collection, bot=bot, chat_id=1)
    assert task is not None
    await task

    assert BUSY_TEXT in bot.messages[0]["text"]


@pytest.mark.asyncio
async def test_start_manual_collection_swallows_unexpected_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bot = FakeBot()
    collection = FakeCollection(error=RuntimeError("database exploded"))

    with caplog.at_level(logging.ERROR):
        task = start_manual_collection(
            collection=collection, bot=bot, chat_id=1
        )
        assert task is not None
        await task

    assert GENERIC_ERROR in bot.messages[0]["text"]
    assert "database exploded" not in bot.messages[0]["text"]
    assert "Unexpected error during manual collection" in caplog.text


@pytest.mark.asyncio
async def test_notifier_falls_back_to_plain_text_once() -> None:
    class FlakyBot:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def send_message(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                raise TelegramBadRequest(None, "message is too long")
            return SimpleNamespace(message_id=1)

    job = Job(
        source_id=1,
        title="<b>Python</b>",
        description="Remote",
        content_hash="hash",
        matched_keywords=["python"],
    )
    notification = JobNotification(
        job=job,
        source_name="RSS feed",
        source_type=SourceType.RSS,
        job_type=JobType.VACANCY,
    )
    bot = FlakyBot()
    notifier = BotNotifier(bot, 10)

    assert await notifier.notify_job(notification) is True
    assert len(bot.calls) == 2
    assert bot.calls[1]["parse_mode"] is None
    assert "&lt;" not in bot.calls[1]["text"]
    assert "Тип: Вакансия" in bot.calls[1]["text"]
    assert "Python" in bot.calls[1]["text"]


@pytest.mark.asyncio
async def test_create_bot_app_reuses_bot_and_registers_everything() -> None:
    services = make_services()
    bot = Bot("123456:TEST")
    try:
        returned_bot, dispatcher = create_bot_app(services, bot=bot)

        assert returned_bot is bot
        assert bot.default.parse_mode == ParseMode.HTML
        assert isinstance(dispatcher.storage, MemoryStorage)
        assert dispatcher["services"] is services
        assert len(dispatcher.sub_routers) == 8
        assert isinstance(
            list(dispatcher.message.outer_middleware)[0], OwnerOnlyMiddleware
        )
        assert isinstance(
            list(dispatcher.callback_query.outer_middleware)[0],
            OwnerOnlyMiddleware,
        )
        assert len(dispatcher.errors.handlers) == 1

        message_handlers = {
            handler.callback.__name__
            for router in dispatcher.sub_routers
            for handler in router.message.handlers
        }
        assert {
            "cmd_start",
            "cmd_menu",
            "cmd_help",
            "cmd_collect",
            "cmd_status",
        } <= message_handlers

        callback_handlers = {
            handler.callback.__name__
            for router in dispatcher.sub_routers
            for handler in router.callback_query.handlers
        }
        assert {"menu_main", "run_manual_callback", "menu_search"} <= callback_handlers

        # Module-level routers are single-parent in aiogram; a second app must
        # still be constructible in the same process (fresh cloned routers).
        _, second = create_bot_app(services, bot=bot)
        assert second is not dispatcher
        assert len(second.sub_routers) == 8
    finally:
        await bot.session.close()


@pytest.mark.asyncio
async def test_create_bot_app_requires_token_when_building_bot() -> None:
    services = make_services(env=Settings(owner_user_id=42, bot_token=None))
    with pytest.raises(RuntimeConfigError):
        create_bot_app(services)

    # A caller-provided bot is reused even when the owner is not configured;
    # the middleware stays fail-closed (refuses every update).
    bot_services = make_services(env=Settings(bot_token=None, owner_user_id=None))
    bot = Bot("123456:TEST")
    try:
        returned_bot, dispatcher = create_bot_app(bot_services, bot=bot)
        assert returned_bot is bot
        middleware = list(dispatcher.message.outer_middleware)[0]
        assert isinstance(middleware, OwnerOnlyMiddleware)
    finally:
        await bot.session.close()
