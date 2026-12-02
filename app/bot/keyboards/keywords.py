"""Keyboards for keyword groups and keywords."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.bot import callbacks
from app.bot.keyboards.common import add_pagination, button_text
from app.domain.entities import Keyword, KeywordGroup, MatchType, Source

GROUP_PAGE_SIZE = 8


def keywords_menu_keyboard(
    groups: list[KeywordGroup],
    page: int,
    *,
    has_next: bool,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for group in groups:
        prefix = "✅" if group.is_active else "⏸"
        builder.row(
            InlineKeyboardButton(
                text=button_text(f"{prefix} {group.name}", 58),
                callback_data=callbacks.kw_view(group.id or 0),
            )
        )
    add_pagination(
        builder,
        prev_callback=callbacks.kw_list(page - 1) if page > 0 else None,
        next_callback=callbacks.kw_list(page + 1) if has_next else None,
    )
    builder.row(
        InlineKeyboardButton(text="➕ Новая группа", callback_data=callbacks.KW_NEW)
    )
    builder.row(
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN)
    )
    return builder.as_markup()


def keyword_group_keyboard(
    group: KeywordGroup,
    include_words: list[Keyword],
    exclude_words: list[Keyword],
) -> InlineKeyboardMarkup:
    group_id = group.id or 0
    builder = InlineKeyboardBuilder()

    for keyword in include_words:
        builder.row(
            InlineKeyboardButton(
                text=button_text(f"🗑 {keyword.value}", 58),
                callback_data=callbacks.kw_delete_word(
                    group_id, keyword.id or 0
                ),
            )
        )
    for keyword in exclude_words:
        builder.row(
            InlineKeyboardButton(
                text=button_text(f"🗑 {keyword.value} (искл.)", 58),
                callback_data=callbacks.kw_delete_word(
                    group_id, keyword.id or 0
                ),
            )
        )

    toggle_label = "⏸ Выключить группу" if group.is_active else "✅ Включить группу"
    builder.row(
        InlineKeyboardButton(
            text=toggle_label, callback_data=callbacks.kw_toggle(group_id)
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="➕ Включить слово",
            callback_data=callbacks.kw_add(group_id, False),
        ),
        InlineKeyboardButton(
            text="🚫 Исключить слово",
            callback_data=callbacks.kw_add(group_id, True),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="✏️ Переименовать",
            callback_data=callbacks.kw_rename(group_id),
        ),
        InlineKeyboardButton(
            text="📡 Источники", callback_data=callbacks.kw_scope(group_id)
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="🗑 Удалить группу", callback_data=callbacks.kw_delete(group_id)
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="‹ К группам", callback_data=callbacks.kw_list(0)
        ),
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN),
    )
    return builder.as_markup()


def keyword_match_type_keyboard(
    group_id: int, *, excluded: bool
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔤 Слово целиком",
            callback_data=callbacks.kw_mode(group_id, excluded, MatchType.WORD),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="🧩 Фраза",
            callback_data=callbacks.kw_mode(group_id, excluded, MatchType.PHRASE),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="🔎 Подстрока",
            callback_data=callbacks.kw_mode(
                group_id, excluded, MatchType.SUBSTRING
            ),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="✖️ Отмена", callback_data=callbacks.kw_view(group_id)
        )
    )
    return builder.as_markup()


def keyword_delete_confirm_keyboard(group_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🗑 Удалить группу",
            callback_data=callbacks.kw_delete_confirm(group_id),
        ),
        InlineKeyboardButton(
            text="↩️ Назад", callback_data=callbacks.kw_view(group_id)
        ),
    )
    return builder.as_markup()


def keyword_scope_keyboard(
    group: KeywordGroup,
    sources: list[Source],
    selected_ids: set[int],
) -> InlineKeyboardMarkup:
    group_id = group.id or 0
    builder = InlineKeyboardBuilder()
    for source in sources:
        source_id = source.id or 0
        mark = "✅" if source_id in selected_ids else "⬜"
        builder.row(
            InlineKeyboardButton(
                text=button_text(f"{mark} {source.name}", 58),
                callback_data=callbacks.kw_scope_toggle(group_id, source_id),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="♾ Все источники", callback_data=callbacks.kw_scope_all(group_id)
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="↩️ К группе", callback_data=callbacks.kw_view(group_id)
        ),
        InlineKeyboardButton(text="↩️ Меню", callback_data=callbacks.MENU_MAIN),
    )
    return builder.as_markup()


__all__ = [
    "GROUP_PAGE_SIZE",
    "keyword_delete_confirm_keyboard",
    "keyword_group_keyboard",
    "keyword_match_type_keyboard",
    "keyword_scope_keyboard",
    "keywords_menu_keyboard",
]
