"""Keyboards for the search screen."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.bot import callbacks


def search_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🚀 Запустить сбор", callback_data=callbacks.RUN_MANUAL
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="🆕 Новые",
            callback_data=callbacks.jobs_list("new", 0),
        )
    )
    builder.row(
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN)
    )
    return builder.as_markup()


__all__ = ["search_keyboard"]
