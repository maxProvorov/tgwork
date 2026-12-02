"""Keyboards for job browsing."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.application.dto import JobWithSource
from app.bot import callbacks
from app.bot.formatting import http_url


def job_card_keyboard(
    job_with_source: JobWithSource,
    kind: str,
    offset: int,
    *,
    has_prev: bool,
    has_next: bool,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    job = job_with_source.job

    link = http_url(job.url)
    if link is not None:
        builder.row(InlineKeyboardButton(text="🔗 Открыть", url=link))

    if kind == "new" and job.id is not None:
        builder.row(
            InlineKeyboardButton(
                text="✅ Просмотрено",
                callback_data=callbacks.jobs_mark_viewed(job.id, kind, offset),
            )
        )

    nav: list[InlineKeyboardButton] = []
    if has_prev:
        nav.append(
            InlineKeyboardButton(
                text="‹ Назад", callback_data=callbacks.jobs_list(kind, offset - 1)
            )
        )
    if has_next:
        nav.append(
            InlineKeyboardButton(
                text="Вперёд ›", callback_data=callbacks.jobs_list(kind, offset + 1)
            )
        )
    if nav:
        builder.row(*nav)

    builder.row(
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN)
    )
    return builder.as_markup()


def jobs_empty_keyboard(kind: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔄 Обновить", callback_data=callbacks.jobs_list(kind, 0)
        )
    )
    builder.row(
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN)
    )
    return builder.as_markup()


__all__ = ["job_card_keyboard", "jobs_empty_keyboard"]
