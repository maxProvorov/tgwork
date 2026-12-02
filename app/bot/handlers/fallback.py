"""Fallback handlers: stale buttons and unknown text."""

from __future__ import annotations

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot.keyboards import main_menu_keyboard
from app.bot.ui import safe_answer

router = Router(name="fallback")


@router.callback_query()
async def stale_callback(callback: CallbackQuery) -> None:
    await safe_answer(
        callback,
        "Кнопка устарела. Откройте /menu и попробуйте снова.",
        show_alert=True,
    )


@router.message()
async def unknown_message(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "🤔 Не понял. Используйте /menu, чтобы открыть разделы, "
        "или /help для списка команд.",
        reply_markup=main_menu_keyboard(),
    )


__all__ = ["router"]
