"""Common inline-keyboard building blocks."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.bot import callbacks


def button_text(value: object, limit: int = 60) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        return "—"
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def main_menu_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🔎 Поиск", callback_data=callbacks.MENU_SEARCH),
        InlineKeyboardButton(text="📡 Источники", callback_data=callbacks.MENU_SOURCES),
    )
    builder.row(
        InlineKeyboardButton(
            text="🔑 Ключевые слова", callback_data=callbacks.MENU_KEYWORDS
        ),
        InlineKeyboardButton(
            text="🆕 Предложения", callback_data=callbacks.MENU_NEW_JOBS
        ),
    )
    builder.row(
        InlineKeyboardButton(text="🕘 История", callback_data=callbacks.MENU_HISTORY),
        InlineKeyboardButton(text="📊 Статистика", callback_data=callbacks.MENU_STATS),
    )
    builder.row(
        InlineKeyboardButton(text="⚙️ Настройки", callback_data=callbacks.MENU_SETTINGS)
    )
    return builder.as_markup()


def menu_button() -> InlineKeyboardButton:
    return InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN)


def back_menu_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(menu_button())
    return builder.as_markup()


def cancel_keyboard(callback_data: str, *, label: str = "✖️ Отмена") -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text=label, callback_data=callback_data))
    return builder.as_markup()


def confirm_keyboard(
    confirm_callback: str,
    cancel_callback: str,
    *,
    confirm_label: str = "🗑 Удалить",
    cancel_label: str = "↩️ Назад",
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=confirm_label, callback_data=confirm_callback),
        InlineKeyboardButton(text=cancel_label, callback_data=cancel_callback),
    )
    return builder.as_markup()


def add_pagination(
    builder: InlineKeyboardBuilder,
    *,
    prev_callback: str | None,
    next_callback: str | None,
) -> None:
    row: list[InlineKeyboardButton] = []
    if prev_callback is not None:
        row.append(
            InlineKeyboardButton(text="‹ Назад", callback_data=prev_callback)
        )
    if next_callback is not None:
        row.append(
            InlineKeyboardButton(text="Вперёд ›", callback_data=next_callback)
        )
    if row:
        builder.row(*row)


__all__ = [
    "add_pagination",
    "back_menu_keyboard",
    "button_text",
    "cancel_keyboard",
    "confirm_keyboard",
    "main_menu_keyboard",
    "menu_button",
]
