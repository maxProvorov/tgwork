"""aiogram management bot for the local job aggregator."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.bot.services import BotServices

if TYPE_CHECKING:  # pragma: no cover
    from app.bot.app import create_bot_app


def __getattr__(name: str) -> Any:
    if name == "create_bot_app":
        from app.bot.app import create_bot_app

        return create_bot_app
    raise AttributeError(name)


__all__ = ["BotServices", "create_bot_app"]
