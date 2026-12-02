"""Statistics screens."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.bot import callbacks
from app.bot.formatting import (
    escape_html,
    format_datetime_local,
    run_status_label,
    trigger_label,
)
from app.bot.keyboards import stats_keyboard
from app.bot.services import BotServices
from app.bot.ui import safe_answer, show_callback
from app.domain.entities import CollectionRun

router = Router(name="stats")


def _run_line(run: CollectionRun, names: dict[int, str]) -> str:
    source = escape_html(names.get(run.source_id, f"#{run.source_id}"))
    return (
        f"• {format_datetime_local(run.started_at)} · {source} · "
        f"{escape_html(run_status_label(run.status))} · "
        f"{run.items_fetched}/{run.items_new}"
    )


async def _stats_view(services: BotServices) -> tuple[str, InlineKeyboardMarkup]:
    overview = await services.stats.overview()
    runs = await services.stats.recent_runs(limit=5)
    names = {item.source_id: item.name for item in overview.per_source}

    lines = [
        "📊 <b>Статистика</b>",
        (
            "<b>Объявлений:</b> "
            f"{overview.total_jobs} (новых {overview.new_jobs}, "
            f"просмотрено {overview.viewed_jobs})"
        ),
        (
            "<b>Источники:</b> "
            f"{overview.active_sources} активных из {overview.total_sources}"
        ),
        f"<b>Интервал сбора:</b> каждые {overview.interval_minutes} мин",
        (
            "<b>Сбор:</b> "
            + ("✅ включён" if overview.collection_enabled else "⏸ на паузе")
        ),
        (
            "<b>Уведомления:</b> "
            + (
                "✅ включены"
                if overview.notifications_enabled
                else "⏸ выключены"
            )
        ),
    ]

    if overview.last_run is not None:
        run = overview.last_run
        lines.append(
            "<b>Последний запуск:</b> "
            f"{format_datetime_local(run.started_at)} · "
            f"{escape_html(run_status_label(run.status))} · "
            f"{escape_html(trigger_label(run.trigger))}"
        )
    else:
        lines.append("<b>Последний запуск:</b> —")

    lines.append("")
    lines.append("<b>Последние запуски:</b>")
    if runs:
        lines.extend(_run_line(run, names) for run in runs)
    else:
        lines.append("—")

    return "\n".join(lines), stats_keyboard()


@router.message(Command("status"))
async def cmd_status(message: Message, services: BotServices) -> None:
    text, markup = await _stats_view(services)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data == callbacks.MENU_STATS)
async def menu_stats(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    await state.clear()
    await safe_answer(callback)
    text, markup = await _stats_view(services)
    await show_callback(callback, text, markup)


@router.callback_query(F.data == callbacks.STATS_SHOW)
async def stats_refresh(
    callback: CallbackQuery, services: BotServices
) -> None:
    await safe_answer(callback)
    text, markup = await _stats_view(services)
    await show_callback(callback, text, markup)


__all__ = ["router"]
