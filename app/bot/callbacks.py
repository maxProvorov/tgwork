"""Callback-data builders for the management bot.

Telegram limits callback data to 64 bytes, so every builder goes through
:func:`_data`, which fails loudly while building a keyboard instead of at
runtime.  Keeping the strings in one module makes keyboards and handlers agree
on the wire format.
"""

from __future__ import annotations

from app.domain.entities import JobType, MatchType

MAX_CALLBACK_BYTES = 64

# --- Main menu ---------------------------------------------------------------
MENU_MAIN = "menu:main"
MENU_SEARCH = "menu:search"
MENU_SOURCES = "menu:sources"
MENU_KEYWORDS = "menu:keywords"
MENU_NEW_JOBS = "menu:new"
MENU_HISTORY = "menu:history"
MENU_STATS = "menu:stats"
MENU_SETTINGS = "menu:settings"

# --- Shared actions ----------------------------------------------------------
RUN_MANUAL = "run:manual"

# --- Sources -----------------------------------------------------------------
def _data(*parts: object) -> str:
    value = ":".join(str(part) for part in parts)
    if len(value.encode("utf-8")) > MAX_CALLBACK_BYTES:
        raise ValueError(f"callback data is longer than 64 bytes: {value!r}")
    return value


def src_list(page: int) -> str:
    return _data("src", "list", page)


def src_view(source_id: int) -> str:
    return _data("src", "view", source_id)


def src_toggle(source_id: int) -> str:
    return _data("src", "toggle", source_id)


def src_check(source_id: int) -> str:
    return _data("src", "check", source_id)


def src_delete(source_id: int) -> str:
    return _data("src", "delete", source_id)


def src_delete_confirm(source_id: int) -> str:
    return _data("src", "delete_confirm", source_id)


def src_job_type(source_id: int, job_type: JobType | str) -> str:
    value = job_type.value if isinstance(job_type, JobType) else str(job_type)
    return _data("src", "job_type", source_id, value)


SRC_ADD = "src:add"
SRC_ADD_TELEGRAM = "src:add_telegram"
SRC_ADD_RSS = "src:add_rss"
SRC_ADD_REMOTEOK = "src:add_remoteok"
SRC_DIALOGS = "src:dialogs"


def src_dialogs_page(page: int) -> str:
    return _data("src", "dialogs", page)


def src_add_dialog(index: int) -> str:
    return _data("src", "add_dialog", index)


# --- Scan window / context ---------------------------------------------------
def src_scan_menu(source_id: int) -> str:
    return _data("src", "scan", source_id)


def src_scan_since(source_id: int) -> str:
    return _data("src", "scan_since", source_id)


def src_scan_until(source_id: int) -> str:
    return _data("src", "scan_until", source_id)


def src_scan_clear(source_id: int) -> str:
    return _data("src", "scan_clear", source_id)


def src_reset(source_id: int) -> str:
    return _data("src", "reset", source_id)


def src_reset_cursor(source_id: int) -> str:
    return _data("src", "reset_cursor", source_id)


def src_reset_confirm(source_id: int) -> str:
    return _data("src", "reset_confirm", source_id)


# --- Keywords ----------------------------------------------------------------
def kw_list(page: int) -> str:
    return _data("kw", "list", page)


def kw_view(group_id: int) -> str:
    return _data("kw", "view", group_id)


def kw_toggle(group_id: int) -> str:
    return _data("kw", "toggle", group_id)


def kw_rename(group_id: int) -> str:
    return _data("kw", "rename", group_id)


def kw_delete(group_id: int) -> str:
    return _data("kw", "delete", group_id)


def kw_delete_confirm(group_id: int) -> str:
    return _data("kw", "delete_confirm", group_id)


KW_NEW = "kw:new"


def kw_add(group_id: int, excluded: bool) -> str:
    return _data("kw", "add", group_id, 1 if excluded else 0)


def kw_mode(group_id: int, excluded: bool, match_type: MatchType | str) -> str:
    value = (
        match_type.value if isinstance(match_type, MatchType) else str(match_type)
    )
    return _data("kw", "mode", group_id, 1 if excluded else 0, value)


def kw_delete_word(group_id: int, keyword_id: int) -> str:
    return _data("kw", "delete_word", group_id, keyword_id)


def kw_scope(group_id: int) -> str:
    return _data("kw", "scope", group_id)


def kw_scope_toggle(group_id: int, source_id: int) -> str:
    return _data("kw", "scope_toggle", group_id, source_id)


def kw_scope_all(group_id: int) -> str:
    return _data("kw", "scope_all", group_id)


# --- Jobs --------------------------------------------------------------------
def jobs_list(kind: str, offset: int) -> str:
    return _data("jobs", "list", kind, offset)


def jobs_mark_viewed(job_id: int, kind: str, offset: int) -> str:
    return _data("jobs", "viewed", job_id, kind, offset)


# --- Statistics --------------------------------------------------------------
STATS_SHOW = "stats:show"

# --- Settings ----------------------------------------------------------------
SETTINGS_SHOW = "set:show"
SETTINGS_CUSTOM_INTERVAL = "set:custom_interval"
SETTINGS_TOGGLE_NOTIFICATIONS = "set:toggle_notifications"
SETTINGS_TOGGLE_COLLECTION = "set:toggle_collection"
SETTINGS_CHECK_TELEGRAM = "set:check_telegram"


def settings_interval(minutes: int) -> str:
    return _data("set", "interval", minutes)


__all__ = [
    "KW_NEW",
    "MAX_CALLBACK_BYTES",
    "MENU_HISTORY",
    "MENU_KEYWORDS",
    "MENU_MAIN",
    "MENU_NEW_JOBS",
    "MENU_SEARCH",
    "MENU_SETTINGS",
    "MENU_SOURCES",
    "MENU_STATS",
    "RUN_MANUAL",
    "SETTINGS_CHECK_TELEGRAM",
    "SETTINGS_CUSTOM_INTERVAL",
    "SETTINGS_SHOW",
    "SETTINGS_TOGGLE_COLLECTION",
    "SETTINGS_TOGGLE_NOTIFICATIONS",
    "SRC_ADD",
    "SRC_ADD_REMOTEOK",
    "SRC_ADD_RSS",
    "SRC_ADD_TELEGRAM",
    "SRC_DIALOGS",
    "STATS_SHOW",
    "jobs_list",
    "jobs_mark_viewed",
    "kw_add",
    "kw_delete",
    "kw_delete_confirm",
    "kw_delete_word",
    "kw_list",
    "kw_mode",
    "kw_rename",
    "kw_scope",
    "kw_scope_all",
    "kw_scope_toggle",
    "kw_toggle",
    "kw_view",
    "settings_interval",
    "src_add_dialog",
    "src_check",
    "src_delete",
    "src_delete_confirm",
    "src_dialogs_page",
    "src_job_type",
    "src_list",
    "src_reset",
    "src_reset_confirm",
    "src_reset_cursor",
    "src_scan_clear",
    "src_scan_menu",
    "src_scan_since",
    "src_scan_until",
    "src_toggle",
    "src_view",
]
