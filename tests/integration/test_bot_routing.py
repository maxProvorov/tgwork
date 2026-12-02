"""Bot routing integration tests with a fake aiogram transport.

The dispatcher, routers, owner middleware, services and temporary SQLite
database are real.  Only the Telegram HTTP session is replaced, so no bot token
is used against Telegram and no network request is made.
"""

from __future__ import annotations

from datetime import datetime, timezone
from itertools import count
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from app.application.use_cases import (
    CollectionService,
    JobService,
    KeywordService,
    SettingsService,
    SourceService,
    StatsService,
)
from app.bot.app import create_bot_app
from app.bot.middlewares import REFUSAL_TEXT
from app.bot.services import BotServices
from app.core.config import Settings
from app.core.scheduler import CollectionScheduler
from app.domain.entities import Source, SourceType
from app.domain.interfaces import JobNotification
from app.infrastructure.database import Database
from app.infrastructure.sources.registry import SourceRegistryImpl

OWNER_ID = 424242
OTHER_ID = 777777
BOT_TOKEN = "123456:TEST"

_update_ids = count(1)
_message_ids = count(1000)


class FakeSession(BaseSession):
    """BaseSession double: records methods and returns benign results."""

    def __init__(self) -> None:
        super().__init__()
        self.methods: list[object] = []
        self.closed = False

    async def close(self) -> None:
        self.closed = True

    async def stream_content(  # pragma: no cover - never used by the bot
        self,
        url: str,
        headers: dict | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ):
        yield b""

    async def make_request(self, bot: Bot, method, timeout: int | None = None):
        self.methods.append(method)
        if isinstance(method, SendMessage):
            return Message(
                message_id=next(_message_ids),
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type="private"),
                text=method.text,
            )
        # AnswerCallbackQuery expects bool; EditMessageText accepts Message|bool.
        return True


class RecordingNotifier:
    def __init__(self) -> None:
        self.notifications: list[JobNotification] = []
        self.texts: list[str] = []

    async def notify_job(self, notification: JobNotification) -> bool:
        self.notifications.append(notification)
        return True

    async def notify_text(self, text: str) -> bool:
        self.texts.append(text)
        return True


def _user(user_id: int) -> User:
    return User(id=user_id, is_bot=False, first_name="Test")


def _message(user_id: int, text: str) -> Message:
    return Message(
        message_id=next(_message_ids),
        date=datetime.now(timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=_user(user_id),
        text=text,
    )


def _message_update(user_id: int, text: str) -> Update:
    return Update(update_id=next(_update_ids), message=_message(user_id, text))


def _callback_update(user_id: int, data: str) -> Update:
    source_message = _message(user_id, "screen")
    return Update(
        update_id=next(_update_ids),
        callback_query=CallbackQuery(
            id=f"callback-{next(_update_ids)}",
            from_user=_user(user_id),
            chat_instance="test-chat-instance",
            data=data,
            message=source_message,
        ),
    )


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        bot_token=BOT_TOKEN,
        owner_user_id=OWNER_ID,
        telegram_api_id=None,
        telegram_api_hash=None,
        telegram_session_name=str(tmp_path / "sessions" / "telegram"),
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'bot.db'}",
        data_dir=tmp_path,
        sessions_dir=tmp_path / "sessions",
        log_file=None,
        timezone="UTC",
    )


async def _build(
    tmp_path: Path,
) -> tuple[Bot, Dispatcher, FakeSession, Database, CollectionScheduler]:
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'bot.db'}")
    await database.migrate()

    env = _settings(tmp_path)
    registry = SourceRegistryImpl([])
    notifier = RecordingNotifier()
    app_settings = SettingsService(database.uow)
    collection = CollectionService(database.uow, registry, notifier)
    scheduler = CollectionScheduler(
        collection,
        app_settings,
        default_interval_minutes=30,
        timezone="UTC",
    )

    services = BotServices(
        env=env,
        sources=SourceService(database.uow, registry),
        keywords=KeywordService(database.uow),
        jobs=JobService(database.uow),
        app_settings=app_settings,
        stats=StatsService(database.uow),
        collection=collection,
        scheduler=scheduler,
        notifier=notifier,
        telegram=None,
    )

    session = FakeSession()
    bot = Bot(BOT_TOKEN, session=session)
    _, dispatcher = create_bot_app(services, bot=bot)
    return bot, dispatcher, session, database, scheduler


def _sends(session: FakeSession) -> list[SendMessage]:
    return [method for method in session.methods if isinstance(method, SendMessage)]


def _edits(session: FakeSession) -> list[EditMessageText]:
    return [
        method for method in session.methods if isinstance(method, EditMessageText)
    ]


def _answers(session: FakeSession) -> list[AnswerCallbackQuery]:
    return [
        method
        for method in session.methods
        if isinstance(method, AnswerCallbackQuery)
    ]


async def test_owner_start_and_menu_callbacks_render_real_screens(
    tmp_path: Path,
) -> None:
    bot, dispatcher, session, database, _ = await _build(tmp_path)
    try:
        session.methods.clear()
        await dispatcher.feed_update(bot, _message_update(OWNER_ID, "/start"))
        sends = _sends(session)
        assert len(sends) == 1
        assert sends[0].chat_id == OWNER_ID
        assert "Привет" in (sends[0].text or "")
        assert "Новых предложений" in (sends[0].text or "")
        assert sends[0].reply_markup is not None

        cases = [
            ("menu:main", "Главное меню"),
            ("menu:stats", "Статистика"),
            ("menu:sources", "Источники"),
            ("menu:keywords", "Ключевые слова"),
            ("menu:new", "Новые предложения"),
            ("menu:settings", "Настройки"),
        ]
        for data, fragment in cases:
            session.methods.clear()
            await dispatcher.feed_update(bot, _callback_update(OWNER_ID, data))

            answers = _answers(session)
            edits = _edits(session)
            assert len(answers) == 1, data
            assert len(edits) == 1, (data, session.methods)
            assert edits[0].chat_id == OWNER_ID
            assert fragment in (edits[0].text or ""), data

        for command, fragment in (
            ("/menu", "Главное меню"),
            ("/help", "Помощь"),
            ("/status", "Статистика"),
        ):
            session.methods.clear()
            await dispatcher.feed_update(bot, _message_update(OWNER_ID, command))
            sends = _sends(session)
            assert len(sends) == 1, command
            assert sends[0].chat_id == OWNER_ID
            assert fragment in (sends[0].text or ""), command
    finally:
        await bot.session.close()
        await database.dispose()


async def test_non_owner_is_refused_and_owner_still_works(
    tmp_path: Path,
) -> None:
    bot, dispatcher, session, database, _ = await _build(tmp_path)
    try:
        # A foreign /start must not reach cmd_start.  The only outgoing message
        # is the middleware's short refusal.
        session.methods.clear()
        await dispatcher.feed_update(bot, _message_update(OTHER_ID, "/start"))
        sends = _sends(session)
        assert len(sends) == 1
        assert sends[0].chat_id == OTHER_ID
        assert (sends[0].text or "") == REFUSAL_TEXT
        assert "Привет" not in (sends[0].text or "")
        assert _edits(session) == []

        # A foreign callback gets only the alert; the screen is not edited.
        session.methods.clear()
        await dispatcher.feed_update(bot, _callback_update(OTHER_ID, "menu:main"))
        answers = _answers(session)
        assert len(answers) == 1
        assert (answers[0].text or "") == REFUSAL_TEXT
        assert answers[0].show_alert is True
        assert _edits(session) == []
        assert _sends(session) == []

        # The same callback from the owner still works after the refusals.
        session.methods.clear()
        await dispatcher.feed_update(bot, _callback_update(OWNER_ID, "menu:main"))
        edits = _edits(session)
        assert len(edits) == 1
        assert edits[0].chat_id == OWNER_ID
        assert "Главное меню" in (edits[0].text or "")
    finally:
        await bot.session.close()
        await database.dispose()


async def test_source_scan_controls_are_wired(tmp_path: Path) -> None:
    bot, dispatcher, session, database, _ = await _build(tmp_path)
    try:
        async with database.uow() as uow:
            source = await uow.sources.add(
                Source(
                    name="Test channel",
                    source_type=SourceType.TELEGRAM,
                    identifier="@test_channel",
                )
            )
            await uow.commit()
        assert source.id is not None

        session.methods.clear()
        await dispatcher.feed_update(
            bot, _callback_update(OWNER_ID, f"src:view:{source.id}")
        )
        edits = _edits(session)
        assert len(edits) == 1
        assert "Период сканирования" in (edits[0].text or "")
        assert "Сбросить курсор" not in (edits[0].text or "")  # it is a button
        assert any(
            "Период сканирования" in (button.text or "")
            for row in (
                edits[0].reply_markup.inline_keyboard
                if edits[0].reply_markup
                else []
            )
            for button in row
        )

        session.methods.clear()
        await dispatcher.feed_update(
            bot, _callback_update(OWNER_ID, f"src:scan:{source.id}")
        )
        edits = _edits(session)
        assert len(edits) == 1
        assert "Период сканирования" in (edits[0].text or "")

        # The date FSM is wired to the scan window and resets the cursor.
        session.methods.clear()
        await dispatcher.feed_update(
            bot, _callback_update(OWNER_ID, f"src:scan_since:{source.id}")
        )
        assert _edits(session)
        session.methods.clear()
        await dispatcher.feed_update(
            bot, _message_update(OWNER_ID, "01.12.2026")
        )
        sends = _sends(session)
        assert len(sends) == 1
        assert "Дата начала" in (sends[0].text or "")
        async with database.uow() as uow:
            stored = await uow.sources.get(source.id)
        assert stored is not None
        assert "scan_since" in stored.config
        assert stored.last_processed_id is None

        session.methods.clear()
        await dispatcher.feed_update(
            bot, _callback_update(OWNER_ID, f"src:reset_cursor:{source.id}")
        )
        edits = _edits(session)
        assert len(edits) == 1
        assert "Курсор:" in (edits[0].text or "")

        session.methods.clear()
        await dispatcher.feed_update(
            bot, _callback_update(OWNER_ID, f"src:reset:{source.id}")
        )
        edits = _edits(session)
        assert len(edits) == 1
        assert "Очистить контекст" in (edits[0].text or "")
    finally:
        await bot.session.close()
        await database.dispose()


async def test_owner_commands_do_not_need_network(
    tmp_path: Path,
) -> None:
    """Smoke test: dispatcher construction and /start are fully local."""

    bot, dispatcher, session, database, scheduler = await _build(tmp_path)
    try:
        assert scheduler.next_run_time is None
        assert isinstance(dispatcher, Dispatcher)
        await dispatcher.feed_update(bot, _message_update(OWNER_ID, "/start"))
        assert session.methods
        assert session.closed is False
    finally:
        await bot.session.close()
        await database.dispose()
        assert session.closed is True
