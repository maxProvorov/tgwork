"""Owner-only access control for messages and callbacks."""

from __future__ import annotations

import logging

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, TelegramObject

logger = logging.getLogger(__name__)

REFUSAL_TEXT = "⛔ Доступ запрещён"


class OwnerOnlyMiddleware(BaseMiddleware):
    """Reject every update that does not come from the configured owner.

    Updates without ``from_user`` are ignored: there is no reliable identity
    to compare against, and handlers should not run for them.  For a foreign
    callback query the loader is stopped with an alert; for a foreign message
    the bot sends a short refusal.  The wrapped handler is never called.
    """

    def __init__(self, owner_id: int | None, *, refusal_text: str = REFUSAL_TEXT) -> None:
        self._owner_id = owner_id
        self._refusal_text = refusal_text

    async def __call__(
        self,
        handler,
        event: TelegramObject,
        data: dict,
    ):
        user = getattr(event, "from_user", None)
        if user is None:
            logger.debug("Ignoring update without from_user: %s", type(event).__name__)
            return None

        if self._owner_id is not None and user.id == self._owner_id:
            return await handler(event, data)

        logger.warning(
            "Rejected update from non-owner user id=%s (%s)",
            getattr(user, "id", None),
            type(event).__name__,
        )
        await self._refuse(event)
        return None

    async def _refuse(self, event: TelegramObject) -> None:
        answer = getattr(event, "answer", None)
        if not callable(answer):
            return
        is_callback = (
            isinstance(event, CallbackQuery)
            or hasattr(event, "chat_instance")
            or hasattr(event, "data")
        )
        try:
            if is_callback:
                try:
                    await answer(self._refusal_text, show_alert=True)
                except TypeError:
                    # Lightweight test doubles may not accept ``show_alert``.
                    await answer(self._refusal_text)
            else:
                await answer(self._refusal_text)
        except Exception:  # noqa: BLE001 - refusal must never break the loop
            logger.warning("Could not send access-denied response", exc_info=True)


__all__ = ["OwnerOnlyMiddleware", "REFUSAL_TEXT"]
