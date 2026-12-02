"""Global error handlers for the dispatcher."""

from __future__ import annotations

import logging

from aiogram.exceptions import AiogramError
from aiogram.types import ErrorEvent, Message

# aiogram 3.34 no longer exports ``TelegramError``.
TelegramError = AiogramError

from app.bot.formatting import escape_html
from app.bot.ui import short_error
from app.domain.errors import DomainError

logger = logging.getLogger(__name__)

GENERIC_ERROR = "Внутренняя ошибка, см. лог."


async def _answer_callback(callback, text: str) -> None:
    try:
        await callback.answer(text, show_alert=True)
        return
    except TelegramError:
        logger.debug("Could not deliver callback error", exc_info=True)

    # The callback may already have been answered by the handler; still make
    # the failure visible instead of leaving the user with nothing.
    try:
        message = callback.message
        if message is not None:
            await message.answer(f"⚠️ {escape_html(text)}")
        elif getattr(callback, "bot", None) is not None:
            await callback.bot.send_message(
                chat_id=callback.from_user.id,
                text=f"⚠️ {escape_html(text)}",
            )
    except Exception:  # noqa: BLE001 - error reporting must not raise
        logger.debug("Could not deliver fallback error message", exc_info=True)


async def on_error(event: ErrorEvent) -> bool:
    """Turn domain errors into short alerts and log unexpected exceptions."""

    exc = event.exception
    update = event.update
    callback = update.callback_query
    message = update.message

    if isinstance(exc, DomainError):
        text = short_error(exc, 180)
        logger.warning("Bot domain error: %s", text)
        if callback is not None:
            await _answer_callback(callback, text)
        elif isinstance(message, Message):
            await message.answer(f"⚠️ {escape_html(text)}")
        return True

    logger.error(
        "Unhandled bot error",
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    if callback is not None:
        await _answer_callback(callback, GENERIC_ERROR)
    elif isinstance(message, Message):
        await message.answer(f"⚠️ {escape_html(GENERIC_ERROR)}")
    return True


__all__ = ["GENERIC_ERROR", "on_error"]
