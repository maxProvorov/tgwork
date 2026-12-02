"""Bot assembly: aiogram Bot, Dispatcher, routers and access control."""

from __future__ import annotations

import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from app.bot.handlers import get_routers
from app.bot.handlers.errors import on_error
from app.bot.middlewares import OwnerOnlyMiddleware
from app.bot.services import BotServices

logger = logging.getLogger(__name__)


def create_bot_app(
    services: BotServices, *, bot: Bot | None = None
) -> tuple[Bot, Dispatcher]:
    """Create the aiogram bot and dispatcher.

    A bot created by the composition root is reused unchanged (except that its
    global parse mode is forced to HTML, which the UI relies on).  Otherwise a
    new bot is built from ``services.env.require_bot()``.

    The function performs no network calls and does not import APScheduler, so
    it can be called in tests without a running event loop.
    """

    if bot is None:
        token, owner_id = services.env.require_bot()
        bot = Bot(
            token=token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
    else:
        owner_id = services.env.owner_user_id
        if owner_id is None:
            # Fail closed: the middleware refuses every update if the owner is
            # unknown.  The composition root normally validates this earlier.
            logger.error(
                "OWNER_USER_ID is not set: every bot update will be refused"
            )
        # Handler texts are Telegram HTML; make sure a caller-provided bot
        # uses the same global setting without replacing the instance.
        bot.default.parse_mode = ParseMode.HTML

    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher["services"] = services

    owner_middleware = OwnerOnlyMiddleware(owner_id)
    dispatcher.message.outer_middleware(owner_middleware)
    dispatcher.callback_query.outer_middleware(owner_middleware)

    routers = get_routers()
    for router in routers:
        dispatcher.include_router(router)

    dispatcher.errors.register(on_error)
    logger.debug("Bot dispatcher configured with %s routers", len(routers))
    return bot, dispatcher


__all__ = ["create_bot_app"]
