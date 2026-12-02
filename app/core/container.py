"""Application composition root.

Everything is created once here and injected into the bot, the scheduler and
the use cases.  ``create()`` performs no network calls: it only touches the
local database (Alembic migrations) and constructs lazy adapters.  Network
access happens later, when Telegram is actually read or the bot polls updates.

``start()`` is intentionally lightweight: it validates the configured sources
without contacting remote services, warns about a missing Telegram session and
starts the collection scheduler.  ``run()`` then hands control to aiogram.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from sqlalchemy.engine import make_url

from app.application.dto import CollectionSummary
from app.application.use_cases import (
    CollectionService,
    JobService,
    KeywordService,
    SettingsService,
    SourceService,
    StatsService,
)
from app.bot.app import create_bot_app
from app.bot.formatting import format_collection_summary
from app.bot.notifier import BotNotifier
from app.bot.services import BotServices
from app.core.config import Settings, get_settings
from app.core.scheduler import CollectionScheduler
from app.domain.entities import Source, SourceType, utcnow
from app.domain.interfaces.source import JobSource
from app.infrastructure.database.database import Database
from app.infrastructure.sources.registry import SourceRegistryImpl
from app.infrastructure.sources.remoteok.adapter import RemoteOkSource
from app.infrastructure.sources.rss.adapter import RssSource
from app.infrastructure.sources.telegram.account import TelegramAccount
from app.infrastructure.sources.telegram.adapter import TelegramJobSource

logger = logging.getLogger(__name__)

_TELEGRAM_CHECK_TIMEOUT_SECONDS = 5.0
_FAILURE_MESSAGE_LIMIT = 500


@dataclass
class AppContainer:
    """Fully wired application; create it with :meth:`create`."""

    settings: Settings
    database: Database
    http: httpx.AsyncClient
    telegram: TelegramAccount | None
    registry: SourceRegistryImpl
    notifier: BotNotifier
    services: BotServices
    bot: Bot
    dispatcher: Dispatcher
    scheduler: CollectionScheduler
    started: bool = False

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    @classmethod
    async def create(cls, settings: Settings | None = None) -> "AppContainer":
        """Build the object graph, applying migrations to the database.

        Bot credentials are mandatory (``BOT_TOKEN`` and ``OWNER_USER_ID``);
        Telegram MTProto credentials are optional and only disable Telegram
        sources when absent.  No network request is made here.
        """

        settings = settings or get_settings()
        settings.ensure_directories()
        bot_token, owner_id = settings.require_bot()

        # Created first so the notifier and dispatcher share the same instance.
        bot = Bot(
            token=bot_token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )

        http: httpx.AsyncClient | None = None
        database: Database | None = None
        try:
            database = Database(settings.resolved_database_url)
            await database.migrate()

            http = httpx.AsyncClient(
                headers={"User-Agent": settings.http_user_agent},
                timeout=httpx.Timeout(settings.http_timeout_seconds),
                follow_redirects=True,
            )

            telegram = _create_telegram_account(settings)
            registry = SourceRegistryImpl(
                _build_adapters(http=http, telegram=telegram, settings=settings)
            )

            notifier = BotNotifier(
                bot,
                owner_id,
                max_description_chars=settings.notification_max_description_chars,
            )

            uow_factory = database.uow
            app_settings = SettingsService(
                uow_factory,
                default_interval_minutes=settings.default_interval_minutes,
            )
            keywords = KeywordService(uow_factory)
            jobs = JobService(uow_factory)
            stats = StatsService(uow_factory)
            sources = SourceService(
                uow_factory,
                registry,
                dialog_provider=telegram,
            )
            collection = CollectionService(
                uow_factory,
                registry,
                notifier=notifier,
                limit_per_source=settings.collector_limit_per_source,
                pause_between_sources_seconds=settings.collector_pause_seconds,
            )

            async def _send_failure_summary(summary: CollectionSummary) -> None:
                # Per-job notifications are already sent by CollectionService;
                # only failures need an extra message (otherwise the owner
                # would receive a summary every interval).
                if not summary.failures:
                    return
                current = await app_settings.get()
                if not current.notifications_enabled:
                    return
                text = f"⚠️ {format_collection_summary(summary)}"
                try:
                    delivered = await notifier.notify_text(text)
                except Exception:  # noqa: BLE001 - notifier is best effort
                    logger.exception(
                        "Не удалось отправить сводку об ошибках сбора."
                    )
                    return
                if not delivered:
                    logger.warning(
                        "Сводка об ошибках сбора не доставлена владельцу."
                    )

            scheduler = _create_scheduler(
                collection=collection,
                app_settings=app_settings,
                settings=settings,
                on_summary=_send_failure_summary,
            )

            bot_services = BotServices(
                env=settings,
                sources=sources,
                keywords=keywords,
                jobs=jobs,
                app_settings=app_settings,
                stats=stats,
                collection=collection,
                scheduler=scheduler,
                notifier=notifier,
                telegram=telegram,
            )
            bot, dispatcher = create_bot_app(bot_services, bot=bot)

            logger.info(
                "Композиция собрана: БД %s.", _safe_database_label(settings)
            )
            return cls(
                settings=settings,
                database=database,
                http=http,
                telegram=telegram,
                registry=registry,
                notifier=notifier,
                services=bot_services,
                bot=bot,
                dispatcher=dispatcher,
                scheduler=scheduler,
            )
        except BaseException:
            await _cleanup_partial(bot=bot, http=http, database=database)
            raise

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """Validate configuration and start the collection scheduler.

        Idempotent.  The source check is local only: unsupported or
        misconfigured sources are recorded in ``sources.last_error`` and do not
        prevent the application (and the other sources) from running.
        """

        if self.started:
            return

        await self._check_sources()
        await self._check_telegram()
        await self.scheduler.start()

        self.started = True
        logger.info("Все компоненты запущены.")

    async def run(self) -> None:
        """Start everything and block in aiogram long polling.

        aiogram installs SIGINT/SIGTERM handlers itself; when polling stops,
        all resources are released through :meth:`stop`.
        """

        try:
            await self.start()
            await self.dispatcher.start_polling(self.bot)
        finally:
            await self.stop()

    async def stop(self) -> None:
        """Release every resource; idempotent and never raises."""

        try:
            await self.scheduler.shutdown()
        except Exception:  # noqa: BLE001 - shutdown is best effort
            logger.exception("Не удалось остановить планировщик сбора.")

        # Do not pull the database/HTTP client out from under a source that is
        # still finishing its fetch.  The wait is deliberately short: a stuck
        # network call must not prevent the user from closing the app.
        if bool(getattr(self.services.collection, "is_running", False)):
            logger.info("Ожидание завершения текущего сбора перед остановкой…")
            for _ in range(30):
                if not bool(getattr(self.services.collection, "is_running", False)):
                    break
                await asyncio.sleep(0.1)
            if bool(getattr(self.services.collection, "is_running", False)):
                logger.warning(
                    "Сбор всё ещё выполняется; закрываю ресурсы принудительно."
                )

        if self.telegram is not None:
            try:
                await self.telegram.disconnect()
            except Exception:  # noqa: BLE001
                logger.exception("Не удалось отключить Telegram-аккаунт.")

        try:
            await self.http.aclose()
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось закрыть HTTP-клиент.")

        try:
            await self.bot.session.close()
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось закрыть сессию бота.")

        try:
            await self.database.dispose()
        except Exception:  # noqa: BLE001
            logger.exception("Не удалось закрыть базу данных.")

        self.started = False
        logger.info("Приложение остановлено.")

    # ------------------------------------------------------------------
    # Startup checks
    # ------------------------------------------------------------------
    async def _check_sources(self) -> None:
        """Record configuration problems for active sources (offline)."""

        async with self.database.uow() as uow:
            sources = await uow.sources.list(active_only=True)

        problems: list[tuple[Source, str]] = []
        for source in sources:
            problem = self._source_problem(source)
            if problem is None:
                continue
            problems.append((source, problem))
            logger.warning(
                "Источник «%s» (id=%s) настроен неверно: %s",
                source.name,
                source.id,
                problem,
            )

        if not problems:
            logger.info(
                "Проверка источников: активно %s, все поддерживаются.", len(sources)
            )
            return

        try:
            async with self.database.uow() as uow:
                for source, problem in problems:
                    if source.id is None:
                        continue
                    await uow.sources.record_failure(
                        source.id,
                        error=problem[:_FAILURE_MESSAGE_LIMIT],
                        checked_at=utcnow(),
                    )
                await uow.commit()
        except Exception:  # noqa: BLE001 - startup must not fail on bookkeeping
            logger.exception("Не удалось сохранить ошибки настройки источников.")

    def _source_problem(self, source: Source) -> str | None:
        if not (source.identifier or "").strip():
            return "Не задан идентификатор источника."

        if self.registry.has(source.source_type):
            return None

        source_type = getattr(source.source_type, "value", source.source_type)
        if source_type == SourceType.TELEGRAM.value and self.telegram is None:
            return (
                "Telegram-аккаунт не настроен: задайте TELEGRAM_API_ID и "
                "TELEGRAM_API_HASH и выполните python scripts/login_telegram.py."
            )
        return f"Нет адаптера для типа источника «{source_type}»."

    async def _check_telegram(self) -> None:
        """Warn (never fail) about a missing or unauthorized Telegram session."""

        if self.telegram is None:
            logger.info(
                "Telegram-аккаунт не настроен; Telegram-источники "
                "пропускаются, внешние источники (Remote OK, RSS) работают."
            )
            return

        session_file = Path(f"{self.settings.telegram_session_path}.session")
        if not session_file.exists():
            logger.warning(
                "Файл сессии Telegram не найден (%s). Выполните "
                "python scripts/login_telegram.py; Telegram-источники пока "
                "читать не получится.",
                session_file,
            )
            return

        try:
            status = await asyncio.wait_for(
                self.services.sources.telegram_auth_status(),
                timeout=_TELEGRAM_CHECK_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            logger.warning(
                "Проверка авторизации Telegram заняла больше %.0f с; "
                "продолжаю запуск без неё.",
                _TELEGRAM_CHECK_TIMEOUT_SECONDS,
            )
            return
        except Exception as exc:  # noqa: BLE001 - startup must continue
            logger.warning(
                "Не удалось проверить авторизацию Telegram (%s); продолжаю "
                "запуск.",
                type(exc).__name__,
            )
            return

        if status.authorized:
            details = status.user_name or "аккаунт"
            if status.user_id is not None:
                details = f"{details} (ID {status.user_id})"
            logger.info("Telegram-аккаунт авторизован: %s", details)
        else:
            logger.warning(
                "Telegram-аккаунт не авторизован%s. Выполните "
                "python scripts/login_telegram.py.",
                f": {status.error}" if status.error else "",
            )


# ----------------------------------------------------------------------
# Factory helpers
# ----------------------------------------------------------------------
def _telegram_configured(settings: Settings) -> bool:
    if not settings.telegram_api_id or settings.telegram_api_hash is None:
        return False
    return bool(settings.telegram_api_hash.get_secret_value().strip())


def _create_telegram_account(settings: Settings) -> TelegramAccount | None:
    """Build the lazy Telethon account, or explain why Telegram is disabled."""

    if not _telegram_configured(settings):
        logger.warning(
            "TELEGRAM_API_ID/TELEGRAM_API_HASH не заданы: Telegram-источники "
            "отключены, Remote OK и RSS работают. Для чтения аккаунта "
            "заполните .env и выполните python scripts/login_telegram.py."
        )
        return None
    return TelegramAccount(settings)


def _build_adapters(
    *,
    http: httpx.AsyncClient,
    telegram: TelegramAccount | None,
    settings: Settings,
) -> list[JobSource]:
    adapters: list[JobSource] = [RemoteOkSource(http), RssSource(http)]
    if telegram is not None:
        adapters.append(
            TelegramJobSource(
                telegram,
                settings.telegram_initial_limit,
                settings.telegram_flood_sleep_threshold,
            )
        )
    return adapters


def _create_scheduler(
    *,
    collection: CollectionService,
    app_settings: SettingsService,
    settings: Settings,
    on_summary: Callable[[CollectionSummary], Awaitable[None]] | None,
) -> CollectionScheduler:
    """Create the scheduler, falling back to the system timezone if needed."""

    timezone = settings.timezone or None
    try:
        return CollectionScheduler(
            collection,
            app_settings,
            default_interval_minutes=settings.default_interval_minutes,
            on_summary=on_summary,
            timezone=timezone,
        )
    except Exception:  # noqa: BLE001 - a bad timezone must not block startup
        if timezone is None:
            raise
        logger.warning(
            "Не удалось применить часовой пояс %r; использую системный.",
            timezone,
            exc_info=True,
        )
        return CollectionScheduler(
            collection,
            app_settings,
            default_interval_minutes=settings.default_interval_minutes,
            on_summary=on_summary,
        )


def _safe_database_label(settings: Settings) -> str:
    """Describe the database without leaking credentials from the URL."""

    try:
        url = make_url(settings.resolved_database_url)
    except Exception:  # noqa: BLE001 - logging must never break startup
        return "неизвестно"
    if url.drivername.startswith("sqlite"):
        return url.database or "SQLite (в памяти)"
    return f"{url.drivername}://{url.host or '?'}/{url.database or ''}"


async def _cleanup_partial(
    *,
    bot: Bot,
    http: httpx.AsyncClient | None,
    database: Database | None,
) -> None:
    """Close resources created before a failed ``AppContainer.create``."""

    if http is not None:
        try:
            await http.aclose()
        except Exception:  # noqa: BLE001
            logger.debug("Failed to close HTTP client after error", exc_info=True)
    if database is not None:
        try:
            await database.dispose()
        except Exception:  # noqa: BLE001
            logger.debug("Failed to dispose database after error", exc_info=True)
    try:
        await bot.session.close()
    except Exception:  # noqa: BLE001
        logger.debug("Failed to close bot session after error", exc_info=True)


__all__ = ["AppContainer"]
