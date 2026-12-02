"""Keyboards for statistics and settings."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.bot import callbacks
from app.domain.entities import AppSettings


def stats_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔄 Обновить", callback_data=callbacks.STATS_SHOW
        )
    )
    builder.row(
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN)
    )
    return builder.as_markup()


def settings_keyboard(settings: AppSettings) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⏱ 15 мин", callback_data=callbacks.settings_interval(15)
        ),
        InlineKeyboardButton(
            text="⏱ 30 мин", callback_data=callbacks.settings_interval(30)
        ),
        InlineKeyboardButton(
            text="⏱ 60 мин", callback_data=callbacks.settings_interval(60)
        ),
        InlineKeyboardButton(
            text="⏱ 120 мин", callback_data=callbacks.settings_interval(120)
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="✏️ Другой интервал",
            callback_data=callbacks.SETTINGS_CUSTOM_INTERVAL,
        )
    )
    notifications = (
        "🔔 Выключить уведомления"
        if settings.notifications_enabled
        else "🔕 Включить уведомления"
    )
    builder.row(
        InlineKeyboardButton(
            text=notifications,
            callback_data=callbacks.SETTINGS_TOGGLE_NOTIFICATIONS,
        )
    )
    collection = (
        "⏸ Приостановить сбор"
        if settings.collection_enabled
        else "▶️ Возобновить сбор"
    )
    builder.row(
        InlineKeyboardButton(
            text=collection,
            callback_data=callbacks.SETTINGS_TOGGLE_COLLECTION,
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="🚀 Запустить сбор", callback_data=callbacks.RUN_MANUAL
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="🔐 Проверить Telegram",
            callback_data=callbacks.SETTINGS_CHECK_TELEGRAM,
        )
    )
    builder.row(
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN)
    )
    return builder.as_markup()


__all__ = ["settings_keyboard", "stats_keyboard"]
