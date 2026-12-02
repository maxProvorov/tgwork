"""Search screen and manual collection commands."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.bot import callbacks
from app.bot.actions import (
    BUSY_TEXT,
    STARTED_TEXT,
    manual_run_blocked_reason,
    start_manual_collection,
)
from app.bot.formatting import escape_html, format_datetime_local, run_status_label
from app.bot.keyboards import search_keyboard
from app.bot.services import BotServices
from app.bot.ui import safe_answer, show_callback

router = Router(name="menu")


def _last_run_text(runs) -> str:
    if not runs:
        return "—"
    run = runs[0]
    return (
        f"{format_datetime_local(run.started_at)} · "
        f"{escape_html(run_status_label(run.status))}"
    )


async def _search_view(
    services: BotServices,
) -> tuple[str, InlineKeyboardMarkup]:
    new_count = await services.jobs.count_new()
    runs = await services.stats.recent_runs(limit=1)
    busy = manual_run_blocked_reason(services.collection) is not None
    text = (
        "🔎 <b>Поиск</b>\n\n"
        f"🆕 Новых предложений: <b>{new_count}</b>\n"
        f"🕘 Последний запуск: {_last_run_text(runs)}\n"
    )
    if busy:
        text += "\n⏳ Сейчас выполняется сбор. Новые результаты появятся после завершения.\n"
    text += "\nЗапустите сбор вручную или откройте новые предложения."
    return text, search_keyboard()


@router.callback_query(F.data == callbacks.MENU_SEARCH)
async def menu_search(
    callback: CallbackQuery, services: BotServices
) -> None:
    await safe_answer(callback)
    text, markup = await _search_view(services)
    await show_callback(callback, text, markup)


@router.callback_query(F.data == callbacks.RUN_MANUAL)
async def run_manual_callback(
    callback: CallbackQuery, services: BotServices
) -> None:
    bot = getattr(callback, "bot", None)
    if bot is None:  # pragma: no cover - aiogram always provides a bot
        await safe_answer(callback, "Бот недоступен", show_alert=True)
        return
    chat_id = callback.from_user.id
    message = getattr(callback, "message", None)
    chat = getattr(message, "chat", None)
    if chat is not None and getattr(chat, "id", None) is not None:
        chat_id = chat.id
    task = start_manual_collection(
        collection=services.collection,
        bot=bot,
        chat_id=chat_id,
    )
    if task is None:
        await safe_answer(callback, BUSY_TEXT, show_alert=True)
        return
    await safe_answer(callback, STARTED_TEXT)


@router.message(Command("collect"))
async def cmd_collect(message: Message, services: BotServices) -> None:
    if message.bot is None:  # pragma: no cover - aiogram always provides a bot
        await message.answer("Бот недоступен")
        return
    task = start_manual_collection(
        collection=services.collection,
        bot=message.bot,
        chat_id=message.chat.id,
    )
    if task is None:
        await message.answer(BUSY_TEXT)
        return
    await message.answer(
        f"{STARTED_TEXT}\nСводка придёт в этот чат после завершения."
    )


__all__ = ["router"]
