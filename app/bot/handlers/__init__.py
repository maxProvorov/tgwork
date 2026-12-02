"""Routers included by :func:`app.bot.app.create_bot_app`."""

from __future__ import annotations

from aiogram import Router
from aiogram.dispatcher.event.telegram import TelegramEventObserver

from app.bot.handlers import (
    fallback,
    jobs,
    keywords,
    menu,
    settings,
    sources,
    start,
    stats,
)

_TEMPLATE_ROUTERS = (
    start.router,
    menu.router,
    sources.router,
    keywords.router,
    jobs.router,
    stats.router,
    settings.router,
    fallback.router,
)


def _clone_observer(source: TelegramEventObserver, target: TelegramEventObserver) -> None:
    for middleware in source.outer_middleware:
        target.outer_middleware.register(middleware)
    for middleware in source.middleware:
        target.middleware.register(middleware)
    for handler in source.handlers:
        # ``HandlerObject.filters`` contains already wrapped FilterObject
        # instances.  Passing those back to ``register`` would wrap them a
        # second time, so restore the original filters (keeping MagicFilter
        # instances intact for ``.as_()``).
        originals = [
            item.magic if item.magic is not None else item.callback
            for item in (handler.filters or [])
        ]
        target.register(
            handler.callback,
            *originals,
            flags=dict(handler.flags) or None,
        )


def _clone_router(template: Router) -> Router:
    """Return a fresh router with the same handlers.

    aiogram routers are single-parent objects: the same instance cannot be
    included in two dispatchers.  Cloning keeps module definitions declarative
    while allowing tests and restarts to create a fresh dispatcher safely.
    """

    clone = Router(name=template.name)
    for name, observer in template.observers.items():
        target = getattr(clone, name, None)
        if isinstance(target, TelegramEventObserver):
            _clone_observer(observer, target)
    for sub_router in template.sub_routers:
        clone.include_router(_clone_router(sub_router))
    return clone


def get_routers() -> list[Router]:
    """Return fresh routers in handler-priority order (fallback goes last)."""

    return [_clone_router(template) for template in _TEMPLATE_ROUTERS]


__all__ = ["get_routers"]
