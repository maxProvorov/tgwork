"""Inline keyboards for the management bot."""

from app.bot.keyboards.common import (
    back_menu_keyboard,
    cancel_keyboard,
    confirm_keyboard,
    main_menu_keyboard,
    menu_button,
)
from app.bot.keyboards.jobs import job_card_keyboard, jobs_empty_keyboard
from app.bot.keyboards.keywords import (
    keyword_delete_confirm_keyboard,
    keyword_group_keyboard,
    keyword_match_type_keyboard,
    keyword_scope_keyboard,
    keywords_menu_keyboard,
)
from app.bot.keyboards.menu import search_keyboard
from app.bot.keyboards.settings import settings_keyboard, stats_keyboard
from app.bot.keyboards.sources import (
    dialogs_keyboard,
    source_add_keyboard,
    source_delete_confirm_keyboard,
    source_detail_keyboard,
    source_reset_confirm_keyboard,
    source_scan_keyboard,
    sources_list_keyboard,
    sources_menu_keyboard,
)

__all__ = [
    "back_menu_keyboard",
    "cancel_keyboard",
    "confirm_keyboard",
    "dialogs_keyboard",
    "job_card_keyboard",
    "jobs_empty_keyboard",
    "keyword_delete_confirm_keyboard",
    "keyword_group_keyboard",
    "keyword_match_type_keyboard",
    "keyword_scope_keyboard",
    "keywords_menu_keyboard",
    "main_menu_keyboard",
    "menu_button",
    "search_keyboard",
    "settings_keyboard",
    "source_add_keyboard",
    "source_delete_confirm_keyboard",
    "source_detail_keyboard",
    "source_reset_confirm_keyboard",
    "source_scan_keyboard",
    "sources_list_keyboard",
    "sources_menu_keyboard",
    "stats_keyboard",
]
