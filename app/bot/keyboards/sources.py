"""Keyboards for source management."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.application.dto import SourceStatus
from app.bot import callbacks
from app.bot.keyboards.common import add_pagination, button_text
from app.domain.entities import JobType, Source
from app.domain.interfaces import DialogInfo

SOURCE_PAGE_SIZE = 8
DIALOG_PAGE_SIZE = 8


def sources_menu_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="➕ Добавить источник", callback_data=callbacks.SRC_ADD)
    )
    builder.row(
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN)
    )
    return builder.as_markup()


def sources_list_keyboard(
    statuses: list[SourceStatus], page: int, *, has_next: bool
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for item in statuses:
        source = item.source
        prefix = "✅" if source.is_active else "⏸"
        builder.row(
            InlineKeyboardButton(
                text=button_text(f"{prefix} {source.name}", 58),
                callback_data=callbacks.src_view(source.id or 0),
            )
        )
    add_pagination(
        builder,
        prev_callback=callbacks.src_list(page - 1) if page > 0 else None,
        next_callback=callbacks.src_list(page + 1) if has_next else None,
    )
    builder.row(
        InlineKeyboardButton(text="➕ Добавить", callback_data=callbacks.SRC_ADD),
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN),
    )
    return builder.as_markup()


def source_detail_keyboard(source: Source) -> InlineKeyboardMarkup:
    source_id = source.id or 0
    builder = InlineKeyboardBuilder()
    toggle_label = "⏸ Выключить" if source.is_active else "✅ Включить"
    builder.row(
        InlineKeyboardButton(
            text=toggle_label, callback_data=callbacks.src_toggle(source_id)
        ),
        InlineKeyboardButton(
            text="🔄 Проверить", callback_data=callbacks.src_check(source_id)
        ),
    )
    if source.job_type == JobType.ORDER:
        type_label = "🏷 Сделать вакансией"
        target = JobType.VACANCY
    else:
        type_label = "🏷 Сделать заказом"
        target = JobType.ORDER
    builder.row(
        InlineKeyboardButton(
            text=type_label,
            callback_data=callbacks.src_job_type(source_id, target),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="📅 Период сканирования",
            callback_data=callbacks.src_scan_menu(source_id),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="🔄 Сбросить курсор",
            callback_data=callbacks.src_reset_cursor(source_id),
        ),
        InlineKeyboardButton(
            text="🧹 Очистить найденные",
            callback_data=callbacks.src_reset(source_id),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="🗑 Удалить источник",
            callback_data=callbacks.src_delete(source_id),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="‹ К списку", callback_data=callbacks.src_list(0)
        ),
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN),
    )
    return builder.as_markup()


def source_delete_confirm_keyboard(source_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🗑 Удалить",
            callback_data=callbacks.src_delete_confirm(source_id),
        ),
        InlineKeyboardButton(
            text="↩️ Назад", callback_data=callbacks.src_view(source_id)
        ),
    )
    return builder.as_markup()


def source_scan_keyboard(source_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="📅 С даты", callback_data=callbacks.src_scan_since(source_id)
        ),
        InlineKeyboardButton(
            text="📅 По дату", callback_data=callbacks.src_scan_until(source_id)
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="🧹 Сбросить период",
            callback_data=callbacks.src_scan_clear(source_id),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="‹ К источнику", callback_data=callbacks.src_view(source_id)
        ),
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN),
    )
    return builder.as_markup()


def source_reset_confirm_keyboard(source_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🗑 Удалить найденные",
            callback_data=callbacks.src_reset_confirm(source_id),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="↩️ Назад", callback_data=callbacks.src_view(source_id)
        ),
    )
    return builder.as_markup()


def source_add_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="📨 Telegram-канал", callback_data=callbacks.SRC_ADD_TELEGRAM
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="🗂 Мои диалоги", callback_data=callbacks.SRC_DIALOGS
        )
    )
    builder.row(
        InlineKeyboardButton(text="📰 RSS-лента", callback_data=callbacks.SRC_ADD_RSS)
    )
    builder.row(
        InlineKeyboardButton(
            text="🌐 Remote OK", callback_data=callbacks.SRC_ADD_REMOTEOK
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="‹ К источникам", callback_data=callbacks.src_list(0)
        ),
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN),
    )
    return builder.as_markup()


def dialogs_keyboard(
    dialogs: list[tuple[int, DialogInfo]],
    page: int,
    *,
    has_next: bool,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for index, dialog in dialogs:
        username = f" · @{dialog.username}" if dialog.username else ""
        builder.row(
            InlineKeyboardButton(
                text=button_text(f"{dialog.title}{username}", 58),
                callback_data=callbacks.src_add_dialog(index),
            )
        )
    add_pagination(
        builder,
        prev_callback=callbacks.src_dialogs_page(page - 1) if page > 0 else None,
        next_callback=callbacks.src_dialogs_page(page + 1) if has_next else None,
    )
    builder.row(
        InlineKeyboardButton(
            text="🔄 Обновить", callback_data=callbacks.SRC_DIALOGS
        )
    )
    builder.row(
        InlineKeyboardButton(text="‹ К добавлению", callback_data=callbacks.SRC_ADD),
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN),
    )
    return builder.as_markup()


__all__ = [
    "DIALOG_PAGE_SIZE",
    "SOURCE_PAGE_SIZE",
    "dialogs_keyboard",
    "source_add_keyboard",
    "source_delete_confirm_keyboard",
    "source_detail_keyboard",
    "source_reset_confirm_keyboard",
    "source_scan_keyboard",
    "sources_list_keyboard",
    "sources_menu_keyboard",
]
