"""Background manual collection and shared action helpers."""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot

from app.bot.formatting import escape_html, format_collection_summary
from app.bot.notifier import BotNotifier
from app.bot.ui import short_error
from app.application.use_cases import CollectionService
from app.domain.errors import CollectionBusyError, DomainError

logger = logging.getLogger(__name__)

BUSY_TEXT = "⏳ Сбор уже выполняется. Дождитесь завершения."
STARTED_TEXT = "🚀 Сбор запущен…"
GENERIC_ERROR = "⚠️ Внутренняя ошибка при сборе, см. лог."

_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()


def manual_run_blocked_reason(collection: CollectionService | object) -> str | None:
    """Return a user-facing reason when a manual run cannot start."""

    if bool(getattr(collection, "is_running", False)):
        return BUSY_TEXT
    return None


def start_manual_collection(
    *,
    collection: CollectionService | object,
    bot: Bot,
    chat_id: int,
) -> asyncio.Task[None] | None:
    """Launch ``collect_all`` in the background, returning its task.

    Returns ``None`` when a run is already in progress.  The caller can answer
    the update immediately; the summary is delivered to ``chat_id`` when the
    run finishes.
    """

    if manual_run_blocked_reason(collection) is not None:
        return None
    task = asyncio.create_task(
        _run_and_report(collection=collection, bot=bot, chat_id=chat_id),
        name="manual-collection",
    )
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


async def _run_and_report(
    *, collection: CollectionService | object, bot: Bot, chat_id: int
) -> None:
    notifier = BotNotifier(bot, chat_id)
    try:
        summary = await collection.collect_all(trigger="manual")  # type: ignore[attr-defined]
    except CollectionBusyError:
        await notifier.notify_text(BUSY_TEXT)
    except DomainError as exc:
        message = (
            "⚠️ Не удалось выполнить сбор: "
            f"{escape_html(short_error(exc, 300))}"
        )
        await notifier.notify_text(message)
    except asyncio.CancelledError:
        logger.info("Manual collection task was cancelled")
        raise
    except Exception:  # noqa: BLE001 - background task must not leak
        logger.exception("Unexpected error during manual collection")
        await notifier.notify_text(GENERIC_ERROR)
    else:
        await notifier.notify_text(format_collection_summary(summary))


__all__ = [
    "BUSY_TEXT",
    "GENERIC_ERROR",
    "STARTED_TEXT",
    "manual_run_blocked_reason",
    "start_manual_collection",
]
