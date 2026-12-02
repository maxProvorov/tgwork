"""Application entrypoint.

Run with ``python -m app.main`` (or ``make run``): applies migrations, starts
the collection scheduler and the aiogram long-polling loop, and shuts
everything down gracefully on Ctrl+C/SIGTERM.

Importing this module has no side effects: no ``.env`` read, no directories
and no logging handlers are created until :func:`main` / :func:`amain` runs.
"""

from __future__ import annotations

import asyncio
import logging
import sys

from pydantic import ValidationError

from app.core.config import (
    RuntimeConfigError,
    Settings,
    apply_timezone,
    get_settings,
)
from app.core.container import AppContainer
from app.core.logging import setup_logging

APP_VERSION = "1.0"
logger = logging.getLogger(__name__)

_FIELD_HINTS = {
    "owner_user_id": (
        "OWNER_USER_ID — это ваш числовой Telegram ID (например, 123456789), "
        "а не username. Узнайте ID через @userinfobot или @getmyid_bot."
    ),
    "telegram_api_id": (
        "TELEGRAM_API_ID — число из my.telegram.org (API development tools)."
    ),
    "telegram_api_hash": (
        "TELEGRAM_API_HASH — строка из my.telegram.org, без пробелов."
    ),
    "bot_token": "BOT_TOKEN имеет формат 123456789:AA... (токен от @BotFather).",
    "default_interval_minutes": "DEFAULT_INTERVAL_MINUTES — целое число 5–1440.",
    "collector_limit_per_source": (
        "COLLECTOR_LIMIT_PER_SOURCE — целое число 1–500."
    ),
    "collector_pause_seconds": "COLLECTOR_PAUSE_SECONDS — число 0–60.",
    "telegram_initial_limit": "TELEGRAM_INITIAL_LIMIT — целое число 1–200.",
    "telegram_flood_sleep_threshold": (
        "TELEGRAM_FLOOD_SLEEP_THRESHOLD — целое число 0–600."
    ),
    "http_timeout_seconds": "HTTP_TIMEOUT_SECONDS — число 3–120.",
    "notification_max_description_chars": (
        "NOTIFICATION_MAX_DESCRIPTION_CHARS — целое число 100–3000."
    ),
}


def _config_validation_message(exc: ValidationError) -> str:
    """Explain environment validation errors without leaking secret values."""

    lines = ["проверьте .env / переменные окружения:"]
    for error in exc.errors():
        field = ".".join(str(part) for part in error.get("loc", ())) or "настройка"
        hint = _FIELD_HINTS.get(field)
        if hint:
            lines.append(f"• {hint}")
        else:
            lines.append(f"• {field}: {error.get('msg', 'некорректное значение')}")
    return "\n".join(lines)


def _runtime_config_message(exc: RuntimeConfigError) -> str:
    """Translate a configuration error into an actionable Russian message."""

    text = str(exc)
    if "BOT_TOKEN" in text:
        return (
            "не задан BOT_TOKEN. Создайте бота у @BotFather и укажите токен "
            "в .env (BOT_TOKEN=...) или в переменной окружения."
        )
    if "OWNER_USER_ID" in text:
        return (
            "не задан OWNER_USER_ID. Узнайте свой числовой Telegram ID "
            "(например, через @userinfobot) и укажите его в .env "
            "(OWNER_USER_ID=...)."
        )
    return f"не хватает обязательных настроек: {text}"


async def amain(settings: Settings | None = None) -> int:
    """Async application lifecycle: configure, create, run, stop."""

    settings = settings or get_settings()
    timezone_applied = apply_timezone(settings.timezone)
    setup_logging(
        level=settings.log_level,
        log_file=settings.log_file,
        secrets=settings.secrets(),
    )
    if settings.timezone and not timezone_applied:
        logger.warning(
            "Неизвестный часовой пояс %r; использую системную зону.",
            settings.timezone,
        )
    settings.ensure_directories()

    logger.info("Запуск %s v%s", settings.app_name, APP_VERSION)
    logger.info(
        "Каталог данных: %s; интервал сбора по умолчанию: %s мин.",
        settings.data_dir,
        settings.default_interval_minutes,
    )

    container = await AppContainer.create(settings)
    try:
        await container.run()
    finally:
        await container.stop()

    logger.info("Приложение завершило работу.")
    return 0


def main() -> int:
    """Synchronous wrapper used by ``python -m app.main``.

    Returns a process exit code: ``0`` for a clean shutdown, ``2`` for missing
    mandatory configuration and ``1`` for unexpected failures.
    """

    try:
        return asyncio.run(amain())
    except KeyboardInterrupt:
        logger.info("Остановка по запросу пользователя (Ctrl+C).")
        return 0
    except RuntimeConfigError as exc:
        logger.error(
            "Не удалось запустить приложение: %s", _runtime_config_message(exc)
        )
        return 2
    except ValidationError as exc:
        logger.error(
            "Не удалось запустить приложение: %s",
            _config_validation_message(exc),
        )
        return 2
    except Exception:  # noqa: BLE001 - top-level guard, traceback is logged
        logger.exception("Неожиданная ошибка при запуске приложения")
        return 1


if __name__ == "__main__":  # pragma: no cover - exercised via subprocess
    sys.exit(main())
