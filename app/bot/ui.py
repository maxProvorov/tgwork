"""Small UI helpers shared by callback handlers."""

from __future__ import annotations

import logging

from aiogram.exceptions import AiogramError, TelegramBadRequest

# aiogram 3.34 no longer exports ``TelegramError``; ``AiogramError`` is the
# common base class for API, network and callback-answer failures.
TelegramError = AiogramError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    Message,
    MaybeInaccessibleMessage,
)

logger = logging.getLogger(__name__)


async def safe_answer(
    callback: CallbackQuery,
    text: str | None = None,
    *,
    show_alert: bool = False,
) -> None:
    """Answer a callback exactly as requested, ignoring stale-query errors."""

    try:
        if text is None:
            await callback.answer()
        else:
            await callback.answer(text, show_alert=show_alert)
    except TelegramError:
        logger.debug("Could not answer callback query", exc_info=True)


async def show_callback(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Edit the message a callback came from, with a send fallback.

    ``message is not modified`` is treated as success.  If the message cannot
    be edited (too old / inaccessible), a new message is sent to the owner.
    """

    message: MaybeInaccessibleMessage | None = getattr(callback, "message", None)
    if message is not None and isinstance(message, Message):
        try:
            await message.edit_text(
                text,
                reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
            return
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return
            logger.debug("Could not edit callback message: %s", exc)
        except TelegramError:
            logger.warning("Could not edit callback message", exc_info=True)

    if message is not None:
        try:
            await message.answer(
                text,
                reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
            return
        except TelegramError:
            logger.warning("Could not answer callback message", exc_info=True)

    bot = getattr(callback, "bot", None)
    if bot is not None:
        try:
            user = getattr(callback, "from_user", None)
            chat_id = getattr(user, "id", None)
            if chat_id is None:
                return
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
        except TelegramError:
            logger.warning("Could not send fallback message", exc_info=True)


def short_error(exc: BaseException, limit: int = 300) -> str:
    """Plain-text error suitable for alerts and escaped message bodies."""

    value = str(exc).strip() or exc.__class__.__name__
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


__all__ = ["safe_answer", "short_error", "show_callback"]
