"""Commands and main-menu navigation."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.bot import callbacks
from app.bot.keyboards import main_menu_keyboard
from app.bot.services import BotServices
from app.bot.ui import safe_answer, show_callback

router = Router(name="start")

HELP_TEXT = (
    "ℹ️ <b>Помощь</b>\n\n"
    "<b>Команды:</b>\n"
    "/start — главное меню\n"
    "/menu — меню\n"
    "/collect — запустить сбор сейчас\n"
    "/status — статистика\n"
    "/help — эта справка\n\n"
    "<b>Разделы:</b> поиск, источники, ключевые слова, предложения, "
    "история и настройки доступны кнопками.\n\n"
    "🔒 <b>Безопасность:</b> бот отвечает только владельцу. "
    "Авторизация Telegram-аккаунта выполняется один раз в терминале "
    "(<code>scripts/login_telegram.py</code>). Код подтверждения и пароль "
    "2FA никогда не отправляйте в чат бота."
)


@router.message(CommandStart())
async def cmd_start(
    message: Message, state: FSMContext, services: BotServices
) -> None:
    await state.clear()
    new_count = await services.jobs.count_new()
    text = (
        "👋 <b>Привет!</b>\n\n"
        "Я собираю вакансии и заказы из Telegram, RSS-лент и Remote OK, "
        "фильтрую их по вашим ключевым словам и присылаю подходящие.\n\n"
        f"🆕 Новых предложений: <b>{new_count}</b>\n\n"
        "Выберите раздел:"
    )
    await message.answer(text, reply_markup=main_menu_keyboard())


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "🏠 <b>Главное меню</b>", reply_markup=main_menu_keyboard()
    )


@router.message(Command("help"))
async def cmd_help(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(HELP_TEXT, reply_markup=main_menu_keyboard())


@router.callback_query(F.data == callbacks.MENU_MAIN)
async def menu_main(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await safe_answer(callback)
    await show_callback(
        callback,
        "🏠 <b>Главное меню</b>",
        main_menu_keyboard(),
    )


__all__ = ["HELP_TEXT", "router"]
