"""New offers and history browsing (one card per screen)."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from app.bot import callbacks
from app.bot.formatting import format_job_card
from app.bot.keyboards import job_card_keyboard, jobs_empty_keyboard
from app.bot.services import BotServices
from app.bot.ui import safe_answer, show_callback
from app.domain.errors import ValidationError

router = Router(name="jobs")

KIND_NEW = "new"
KIND_HISTORY = "hist"


def _kind_title(kind: str) -> str:
    if kind == KIND_NEW:
        return "🆕 <b>Новые предложения</b>"
    if kind == KIND_HISTORY:
        return "🕘 <b>История</b>"
    raise ValidationError("Неизвестный раздел предложений")


async def _job_screen(
    services: BotServices, kind: str, offset: int
) -> tuple[str, InlineKeyboardMarkup]:
    title = _kind_title(kind)
    offset = max(0, offset)
    if kind == KIND_NEW:
        items = await services.jobs.list_new(limit=2, offset=offset)
    else:
        items = await services.jobs.list_history(limit=2, offset=offset)

    if not items:
        empty = (
            "Пока нет новых предложений. Запустите сбор в разделе «Поиск»."
            if kind == KIND_NEW
            else "Пока нет просмотренных или архивных предложений."
        )
        return f"{title}\n\n{empty}", jobs_empty_keyboard(kind)

    item = items[0]
    has_next = len(items) > 1
    text = (
        f"{title}\n\n"
        f"{format_job_card(item)}\n\n"
        f"<i>Позиция {offset + 1}</i>"
    )
    markup = job_card_keyboard(
        item,
        kind,
        offset,
        has_prev=offset > 0,
        has_next=has_next,
    )
    return text, markup


def _parse_kind_and_offset(parts: list[str]) -> tuple[str, int]:
    if len(parts) < 4:
        raise ValidationError("Некорректные данные кнопки")
    kind = parts[2]
    _kind_title(kind)
    try:
        offset = int(parts[3])
    except ValueError as exc:
        raise ValidationError("Некорректная позиция") from exc
    return kind, max(0, offset)


@router.callback_query(F.data == callbacks.MENU_NEW_JOBS)
async def menu_new_jobs(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    await state.clear()
    await safe_answer(callback)
    text, markup = await _job_screen(services, KIND_NEW, 0)
    await show_callback(callback, text, markup)


@router.callback_query(F.data == callbacks.MENU_HISTORY)
async def menu_history(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    await state.clear()
    await safe_answer(callback)
    text, markup = await _job_screen(services, KIND_HISTORY, 0)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("jobs:list:"))
async def jobs_list(
    callback: CallbackQuery, services: BotServices
) -> None:
    kind, offset = _parse_kind_and_offset((callback.data or "").split(":"))
    await safe_answer(callback)
    text, markup = await _job_screen(services, kind, offset)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("jobs:viewed:"))
async def jobs_mark_viewed(
    callback: CallbackQuery, services: BotServices
) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) < 5:
        raise ValidationError("Некорректные данные кнопки")
    try:
        job_id = int(parts[2])
    except ValueError as exc:
        raise ValidationError("Некорректный идентификатор") from exc
    kind = parts[3]
    _kind_title(kind)
    try:
        offset = max(0, int(parts[4]))
    except ValueError as exc:
        raise ValidationError("Некорректная позиция") from exc

    await services.jobs.mark_viewed(job_id)
    await safe_answer(callback, "Отмечено как просмотренное")
    text, markup = await _job_screen(services, kind, offset)
    await show_callback(callback, text, markup)


__all__ = ["KIND_HISTORY", "KIND_NEW", "router"]
