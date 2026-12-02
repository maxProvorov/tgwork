"""Settings screens, scheduler controls and text-input flow."""

from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import datetime

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.application.dto import TelegramAuthStatus
from app.bot import callbacks
from app.bot.formatting import escape_html, format_datetime_local, truncate_text
from app.bot.keyboards import cancel_keyboard, settings_keyboard
from app.bot.services import BotServices
from app.bot.states import SettingsForm
from app.bot.ui import safe_answer, short_error, show_callback
from app.domain.errors import DomainError

logger = logging.getLogger(__name__)
router = Router(name="settings")

_MIN_INTERVAL = 5
_MAX_INTERVAL = 1440


async def _call_scheduler(
    services: BotServices, method_name: str, *args: object
) -> tuple[bool, str | None]:
    """Call a scheduler method defensively (it may be a fake or ``None``)."""

    scheduler = getattr(services, "scheduler", None)
    method = getattr(scheduler, method_name, None)
    if not callable(method):
        return False, "Планировщик недоступен"
    try:
        result = method(*args)
        if inspect.isawaitable(result):
            await result
        return True, None
    except Exception:  # noqa: BLE001 - bot must stay usable
        logger.exception("Scheduler call %s failed", method_name)
        return False, "Не удалось обновить планировщик"


async def _next_run_time(services: BotServices) -> datetime | None:
    scheduler = getattr(services, "scheduler", None)
    if scheduler is None:
        return None
    try:
        value = getattr(scheduler, "next_run_time", None)
        if callable(value):
            value = value()
        if inspect.isawaitable(value):
            value = await value
        return value if isinstance(value, datetime) else None
    except Exception:  # noqa: BLE001 - property may be unavailable
        logger.warning("Could not read scheduler.next_run_time", exc_info=True)
        return None


async def _auth_status(services: BotServices) -> TelegramAuthStatus:
    try:
        return await asyncio.wait_for(
            services.sources.telegram_auth_status(),
            timeout=5.0,
        )
    except TimeoutError:
        return TelegramAuthStatus(
            authorized=False,
            error="Проверка Telegram заняла слишком много времени. "
            "Попробуйте позже или проверьте сессию в терминале.",
        )
    except Exception as exc:  # noqa: BLE001 - surfaced instead of crashing
        logger.exception("Could not check Telegram authorization")
        return TelegramAuthStatus(
            authorized=False,
            error=short_error(exc, 200),
        )


def _auth_line(status: TelegramAuthStatus) -> str:
    if status.authorized:
        name = status.user_name or "аккаунт"
        suffix = f" (ID {status.user_id})" if status.user_id is not None else ""
        return f"✅ авторизован: {escape_html(name)}{escape_html(suffix)}"
    if status.error:
        lowered = status.error.lower()
        if "not configured" in lowered or "not expose" in lowered:
            return "⚪ не настроен"
        return f"❌ не авторизован: {escape_html(truncate_text(status.error, 180))}"
    return "❌ не авторизован"


def _auth_check_text(status: TelegramAuthStatus) -> str:
    if status.authorized:
        name = status.user_name or "аккаунт"
        user_id = f" (ID {status.user_id})" if status.user_id is not None else ""
        return f"✅ <b>Telegram:</b> авторизован — {escape_html(name)}{escape_html(user_id)}"
    text = "❌ <b>Telegram:</b> аккаунт не авторизован."
    if status.error:
        text += f"\n{escape_html(truncate_text(status.error, 200))}"
    text += "\nЗапустите <code>scripts/login_telegram.py</code> в терминале."
    return text


async def _settings_view(
    services: BotServices,
    *,
    auth_status: TelegramAuthStatus | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    settings = await services.app_settings.get()
    next_run = await _next_run_time(services)
    if auth_status is None:
        auth_status = await _auth_status(services)

    scheduler = getattr(services, "scheduler", None)
    if scheduler is None:
        next_run_text = "— (планировщик недоступен)"
    else:
        next_run_text = format_datetime_local(next_run)

    lines = [
        "⚙️ <b>Настройки</b>",
        f"<b>Интервал сбора:</b> {settings.interval_minutes} мин",
        f"<b>Следующий запуск:</b> {next_run_text}",
        (
            "<b>Сбор:</b> "
            + ("✅ включён" if settings.collection_enabled else "⏸ на паузе")
        ),
        (
            "<b>Уведомления:</b> "
            + (
                "✅ включены"
                if settings.notifications_enabled
                else "⏸ выключены"
            )
        ),
        f"<b>Telegram-аккаунт:</b> {_auth_line(auth_status)}",
        "",
        "Изменения сохраняются сразу.",
    ]
    return "\n".join(lines), settings_keyboard(settings)


@router.callback_query(F.data == callbacks.MENU_SETTINGS)
async def menu_settings(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    await state.clear()
    await safe_answer(callback)
    text, markup = await _settings_view(services)
    await show_callback(callback, text, markup)


@router.callback_query(F.data == callbacks.SETTINGS_SHOW)
async def settings_show(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    await state.clear()
    await safe_answer(callback)
    text, markup = await _settings_view(services)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("set:interval:"))
async def settings_interval(
    callback: CallbackQuery, services: BotServices
) -> None:
    parts = (callback.data or "").split(":")
    try:
        minutes = int(parts[2])
    except (IndexError, ValueError):
        await safe_answer(callback, "Некорректный интервал", show_alert=True)
        return
    if not _MIN_INTERVAL <= minutes <= _MAX_INTERVAL:
        await safe_answer(
            callback,
            f"Интервал должен быть от {_MIN_INTERVAL} до {_MAX_INTERVAL} минут",
            show_alert=True,
        )
        return
    try:
        await services.app_settings.set_interval(minutes)
    except DomainError as exc:
        await safe_answer(callback, short_error(exc, 180), show_alert=True)
        return

    rescheduled, error = await _call_scheduler(
        services, "reschedule", minutes
    )
    alert = f"Интервал: {minutes} мин"
    if not rescheduled:
        alert += f". {error}"
    await safe_answer(callback, alert, show_alert=not rescheduled)
    text, markup = await _settings_view(services)
    await show_callback(callback, text, markup)


@router.callback_query(F.data == callbacks.SETTINGS_CUSTOM_INTERVAL)
async def settings_custom_interval(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    await state.clear()
    await state.set_state(SettingsForm.interval)
    settings = await services.app_settings.get()
    await safe_answer(callback)
    await show_callback(
        callback,
        "⏱ <b>Свой интервал</b>\n\n"
        f"Текущий интервал: <b>{settings.interval_minutes} мин</b>.\n"
        f"Отправьте целое число от {_MIN_INTERVAL} до {_MAX_INTERVAL} минут.",
        cancel_keyboard(callbacks.SETTINGS_SHOW),
    )


@router.message(SettingsForm.interval, F.text)
async def settings_interval_input(
    message: Message, state: FSMContext, services: BotServices
) -> None:
    raw = (message.text or "").strip()
    try:
        minutes = int(raw)
    except ValueError:
        await message.answer(
            f"⚠️ Нужно целое число от {_MIN_INTERVAL} до {_MAX_INTERVAL}.",
            reply_markup=cancel_keyboard(callbacks.SETTINGS_SHOW),
        )
        return
    if not _MIN_INTERVAL <= minutes <= _MAX_INTERVAL:
        await message.answer(
            f"⚠️ Интервал должен быть от {_MIN_INTERVAL} до {_MAX_INTERVAL} минут.",
            reply_markup=cancel_keyboard(callbacks.SETTINGS_SHOW),
        )
        return

    try:
        await services.app_settings.set_interval(minutes)
    except DomainError as exc:
        await message.answer(
            f"⚠️ {escape_html(short_error(exc, 200))}",
            reply_markup=cancel_keyboard(callbacks.SETTINGS_SHOW),
        )
        return

    rescheduled, error = await _call_scheduler(
        services, "reschedule", minutes
    )
    await state.clear()
    text, markup = await _settings_view(services)
    prefix = f"✅ <b>Интервал: {minutes} мин.</b>"
    if not rescheduled:
        prefix += f"\n⚠️ {escape_html(error or 'Планировщик недоступен')}"
    await message.answer(f"{prefix}\n\n{text}", reply_markup=markup)


@router.callback_query(F.data == callbacks.SETTINGS_TOGGLE_NOTIFICATIONS)
async def settings_toggle_notifications(
    callback: CallbackQuery, services: BotServices
) -> None:
    settings = await services.app_settings.get()
    enabled = not settings.notifications_enabled
    try:
        await services.app_settings.set_notifications(enabled)
    except DomainError as exc:
        await safe_answer(callback, short_error(exc, 180), show_alert=True)
        return
    await safe_answer(
        callback, "Уведомления включены" if enabled else "Уведомления выключены"
    )
    text, markup = await _settings_view(services)
    await show_callback(callback, text, markup)


@router.callback_query(F.data == callbacks.SETTINGS_TOGGLE_COLLECTION)
async def settings_toggle_collection(
    callback: CallbackQuery, services: BotServices
) -> None:
    settings = await services.app_settings.get()
    pause = settings.collection_enabled
    method = "pause" if pause else "resume"
    ok, error = await _call_scheduler(services, method)
    if not ok:
        await safe_answer(
            callback,
            f"{error}. Настройка не изменена.",
            show_alert=True,
        )
        return
    await safe_answer(
        callback, "Сбор приостановлен" if pause else "Сбор возобновлён"
    )
    text, markup = await _settings_view(services)
    await show_callback(callback, text, markup)


@router.callback_query(F.data == callbacks.SETTINGS_CHECK_TELEGRAM)
async def settings_check_telegram(
    callback: CallbackQuery, services: BotServices
) -> None:
    await safe_answer(callback, "Проверяю Telegram…")
    status = await _auth_status(services)
    check = _auth_check_text(status)
    text, markup = await _settings_view(services, auth_status=status)
    await show_callback(callback, f"{check}\n\n{text}", markup)


__all__ = ["router"]
