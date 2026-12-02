"""Source management screens and input flows."""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timezone

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.bot import callbacks
from app.bot.formatting import (
    escape_html,
    format_datetime_local,
    job_type_label,
    source_type_label,
    truncate_text,
)
from app.bot.keyboards import (
    cancel_keyboard,
    dialogs_keyboard,
    source_add_keyboard,
    source_delete_confirm_keyboard,
    source_detail_keyboard,
    source_reset_confirm_keyboard,
    source_scan_keyboard,
    sources_list_keyboard,
    sources_menu_keyboard,
)
from app.bot.keyboards.sources import DIALOG_PAGE_SIZE, SOURCE_PAGE_SIZE
from app.bot.services import BotServices
from app.bot.states import DialogsBrowser, SourceForm
from app.bot.ui import safe_answer, short_error, show_callback
from app.domain.entities import JobType, Source
from app.domain.errors import (
    ConflictError,
    DomainError,
    NotFoundError,
    SourceAuthError,
    SourceError,
    ValidationError,
)
from app.domain.interfaces import DialogInfo
from app.domain.services.scan import scan_window_from_config

logger = logging.getLogger(__name__)
router = Router(name="sources")

ADD_HELP_TEXT = (
    "➕ <b>Добавить источник</b>\n\n"
    "📨 <b>Telegram</b> — публичный канал или чат: @username, ссылка "
    "t.me/... или числовой ID.\n"
    "🗂 <b>Мои диалоги</b> — выбрать из ваших подписок "
    "(загрузка может занять несколько секунд).\n"
    "📰 <b>RSS</b> — URL ленты hh.ru, Habr Career, We Work Remotely и т. п.\n"
    "🌐 <b>Remote OK</b> — официальный API, добавляется сразу."
)


def _parts(callback: CallbackQuery) -> list[str]:
    return (callback.data or "").split(":")


def _int_part(parts: list[str], index: int) -> int:
    try:
        return int(parts[index])
    except (IndexError, ValueError) as exc:
        raise ValidationError("Некорректные данные кнопки") from exc


def _one_line(value: object, limit: int) -> str:
    return truncate_text(" ".join(str(value or "").split()), limit)


_DATE_FORMATS = ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y")


def _parse_user_date(value: str) -> date:
    raw = (value or "").strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ValidationError(
        "Введите дату в формате ДД.ММ.ГГГГ, например 01.12.2026."
    )


def _scan_save_error(exc: BaseException) -> str:
    text = str(exc)
    if "before the end date" in text.lower():
        return (
            "Дата начала позже даты окончания. Измените дату окончания "
            "или сбросьте период."
        )
    return short_error(exc, 250)


def _local_day_bounds(day: date) -> tuple[datetime, datetime]:
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    start = datetime.combine(day, time.min, tzinfo=local_tz)
    end = datetime.combine(day, time.max, tzinfo=local_tz)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def _scan_period_text(window: ScanWindow) -> str:
    if not window.is_set:
        return "не задан (новые сообщения; при сбросе — последние N)"
    parts: list[str] = []
    if window.since is not None:
        parts.append(f"с {format_datetime_local(window.since)}")
    if window.until is not None:
        parts.append(f"по {format_datetime_local(window.until)}")
    return " ".join(parts)


def _source_error(exc: BaseException) -> str:
    if isinstance(exc, ConflictError):
        return "Такой источник уже добавлен."
    if isinstance(exc, SourceAuthError):
        return (
            "Telegram-аккаунт не авторизован. Запустите "
            "scripts/login_telegram.py в терминале."
        )
    if isinstance(exc, SourceError):
        return f"Источник недоступен: {short_error(exc, 250)}"
    if isinstance(exc, ValidationError):
        message = str(exc).lower()
        if "dialog" in message or "telegram account" in message:
            return (
                "Telegram-аккаунт не настроен, поэтому список диалогов "
                "недоступен. Добавьте канал по @username/ссылке или "
                "настройте Telethon через scripts/login_telegram.py."
            )
        return f"Проверьте данные: {short_error(exc, 250)}"
    return f"Не удалось выполнить действие: {short_error(exc, 250)}"


async def _status_of(services: BotServices, source_id: int):
    statuses = await services.sources.source_statuses()
    for item in statuses:
        if item.source.id == source_id:
            return item
    raise NotFoundError(f"Source {source_id} not found")


async def _source_detail_view(
    services: BotServices, source_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    item = await _status_of(services, source_id)
    source = item.source
    window = scan_window_from_config(source.config)
    active = "✅ активен" if source.is_active else "⏸ на паузе"
    lines = [
        f"📡 <b>{escape_html(source.name)}</b>",
        f"<b>Тип:</b> {escape_html(source_type_label(source.source_type))}",
        f"<b>Статус:</b> {active}",
        f"<b>Тип предложений:</b> {escape_html(job_type_label(source.job_type))}",
        (
            "<b>Идентификатор:</b> "
            f"<code>{escape_html(_one_line(source.identifier, 300))}</code>"
        ),
        f"<b>Объявлений:</b> {item.job_count}",
        (
            "<b>Последняя проверка:</b> "
            f"{format_datetime_local(source.last_checked_at)}"
        ),
        f"<b>Период сканирования:</b> {_scan_period_text(window)}",
        (
            "<b>Курсор:</b> "
            f"<code>{escape_html(_one_line(source.last_processed_id or '—', 100))}</code>"
        ),
    ]
    if source.last_error:
        lines.append(
            "<b>Последняя ошибка:</b> "
            f"{escape_html(_one_line(source.last_error, 300))}"
        )
    else:
        lines.append("<b>Последняя ошибка:</b> —")
    if source.error_count:
        lines.append(f"<b>Ошибок подряд:</b> {source.error_count}")

    return "\n".join(lines), source_detail_keyboard(source)


async def _scan_menu_view(
    services: BotServices, source_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    source = await services.sources.get_source(source_id)
    window = scan_window_from_config(source.config)
    text = (
        "📅 <b>Период сканирования</b>\n\n"
        f"Источник: <b>{escape_html(source.name)}</b>\n"
        f"Сейчас: {_scan_period_text(window)}\n\n"
        "«С даты» — читать сообщения начиная с выбранного дня.\n"
        "«По дату» — не читать сообщения позже выбранного дня.\n"
        "Обе границы включают выбранный день.\n\n"
        "Смена периода сбрасывает курсор: следующий сбор начнёт читать "
        "выбранный период заново. Период читается порциями по лимиту "
        "COLLECTOR_LIMIT_PER_SOURCE; при большом объёме повторите сбор "
        "несколько раз. Уже найденные предложения сохраняются и не "
        "дублируются."
    )
    return text, source_scan_keyboard(source_id)


async def _sources_list_view(
    services: BotServices, page: int
) -> tuple[str, InlineKeyboardMarkup]:
    statuses = await services.sources.source_statuses()
    if not statuses:
        return (
            "📡 <b>Источники</b>\n\n"
            "Пока нет ни одного источника. Добавьте Telegram-канал, RSS-ленту "
            "или Remote OK — без источника собирать нечего.",
            sources_menu_keyboard(),
        )

    total = len(statuses)
    max_page = max(0, (total - 1) // SOURCE_PAGE_SIZE)
    page = min(max(0, page), max_page)
    start = page * SOURCE_PAGE_SIZE
    visible = statuses[start : start + SOURCE_PAGE_SIZE]

    lines = [f"📡 <b>Источники</b> · {total}"]
    if total > SOURCE_PAGE_SIZE:
        lines.append(f"Страница {page + 1} из {max_page + 1}")
    lines.append("")

    for number, item in enumerate(visible, start=start + 1):
        source = item.source
        prefix = "✅" if source.is_active else "⏸"
        lines.append(
            f"{number}. {prefix} <b>{escape_html(source.name)}</b> · "
            f"{escape_html(source_type_label(source.source_type))}"
        )
        details = [f"{item.job_count} объявл."]
        checked = source.last_checked_at
        if checked is not None:
            details.append(f"проверен {format_datetime_local(checked)}")
        if source.last_error:
            details.append(
                f"⚠️ {escape_html(_one_line(source.last_error, 90))}"
            )
        lines.append("   " + " · ".join(details))

    has_next = (page + 1) * SOURCE_PAGE_SIZE < total
    return "\n".join(lines), sources_list_keyboard(
        visible, page, has_next=has_next
    )


async def _added_view(
    services: BotServices, source: Source
) -> tuple[str, InlineKeyboardMarkup]:
    if source.id is None:
        raise ValidationError("Источник не был сохранён")
    text, markup = await _source_detail_view(services, source.id)
    return f"✅ <b>Источник добавлен.</b>\n\n{text}", markup


async def _send_detail(message: Message, services: BotServices, source: Source) -> None:
    text, markup = await _added_view(services, source)
    await message.answer(text, reply_markup=markup)


async def _set_job_type(
    services: BotServices, source_id: int, job_type: JobType
) -> None:
    """Change the notification type of a source."""

    await services.sources.set_job_type(source_id, job_type)


def _dialogs_view(
    dialogs: list[DialogInfo], page: int
) -> tuple[str, InlineKeyboardMarkup]:
    total = len(dialogs)
    max_page = max(0, (total - 1) // DIALOG_PAGE_SIZE)
    page = min(max(0, page), max_page)
    start = page * DIALOG_PAGE_SIZE
    end = start + DIALOG_PAGE_SIZE
    visible = [(index, dialogs[index]) for index in range(start, min(end, total))]
    text = (
        "🗂 <b>Мои диалоги</b>\n\n"
        f"Найдено: <b>{total}</b>. Нажмите на канал или чат, чтобы добавить "
        "его как источник.\n"
        f"Страница {page + 1} из {max_page + 1}."
    )
    return text, dialogs_keyboard(
        visible, page, has_next=end < total
    )


@router.callback_query(F.data == callbacks.MENU_SOURCES)
async def menu_sources(callback: CallbackQuery, state: FSMContext, services: BotServices) -> None:
    await state.clear()
    await safe_answer(callback)
    text, markup = await _sources_list_view(services, 0)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:list:"))
async def source_list(callback: CallbackQuery, state: FSMContext, services: BotServices) -> None:
    page = _int_part(_parts(callback), 2)
    await state.clear()
    await safe_answer(callback)
    text, markup = await _sources_list_view(services, page)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:view:"))
async def source_view(callback: CallbackQuery, services: BotServices) -> None:
    source_id = _int_part(_parts(callback), 2)
    await safe_answer(callback)
    text, markup = await _source_detail_view(services, source_id)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:toggle:"))
async def source_toggle(callback: CallbackQuery, services: BotServices) -> None:
    source_id = _int_part(_parts(callback), 2)
    try:
        source = await services.sources.toggle_source(source_id)
    except DomainError as exc:
        await safe_answer(callback, _source_error(exc), show_alert=True)
        return
    await safe_answer(
        callback,
        "Источник включён" if source.is_active else "Источник выключен",
    )
    text, markup = await _source_detail_view(services, source_id)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:check:"))
async def source_check(callback: CallbackQuery, services: BotServices) -> None:
    source_id = _int_part(_parts(callback), 2)
    await safe_answer(callback, "Проверяю источник…")
    note = ""
    try:
        await services.sources.validate_source(source_id)
    except DomainError as exc:
        note = f"⚠️ <b>Проверка не удалась</b>\n{escape_html(short_error(exc, 300))}\n\n"
    except Exception:  # noqa: BLE001 - keep the screen usable
        logger.exception("Unexpected source validation error")
        note = "⚠️ <b>Внутренняя ошибка проверки, см. лог.</b>\n\n"

    text, markup = await _source_detail_view(services, source_id)
    if not note:
        note = "✅ <b>Источник доступен.</b>\n\n"
    await show_callback(callback, note + text, markup)


@router.callback_query(F.data.startswith("src:delete:"))
async def source_delete(callback: CallbackQuery, services: BotServices) -> None:
    source_id = _int_part(_parts(callback), 2)
    source = await services.sources.get_source(source_id)
    await safe_answer(callback)
    text = (
        "🗑 <b>Удалить источник?</b>\n\n"
        f"<b>{escape_html(source.name)}</b>\n\n"
        "История собранных объявлений этого источника тоже будет удалена."
    )
    await show_callback(
        callback, text, source_delete_confirm_keyboard(source_id)
    )


@router.callback_query(F.data.startswith("src:delete_confirm:"))
async def source_delete_confirm(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    source_id = _int_part(_parts(callback), 2)
    try:
        await services.sources.delete_source(source_id)
    except DomainError as exc:
        await safe_answer(callback, _source_error(exc), show_alert=True)
        return
    await state.clear()
    await safe_answer(callback, "Источник удалён")
    text, markup = await _sources_list_view(services, 0)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:job_type:"))
async def source_job_type(callback: CallbackQuery, services: BotServices) -> None:
    parts = _parts(callback)
    source_id = _int_part(parts, 2)
    raw_type = parts[3] if len(parts) > 3 else ""
    try:
        job_type = JobType(raw_type)
    except ValueError as exc:
        raise ValidationError("Неизвестный тип предложений") from exc

    try:
        await _set_job_type(services, source_id, job_type)
    except DomainError as exc:
        await safe_answer(callback, _source_error(exc), show_alert=True)
        return
    await safe_answer(callback, f"Тип: {job_type_label(job_type)}")
    text, markup = await _source_detail_view(services, source_id)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:scan:"))
async def source_scan(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    source_id = _int_part(_parts(callback), 2)
    await state.clear()
    await safe_answer(callback)
    text, markup = await _scan_menu_view(services, source_id)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:scan_since:"))
async def source_scan_since(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    source_id = _int_part(_parts(callback), 2)
    source = await services.sources.get_source(source_id)
    await state.clear()
    await state.set_state(SourceForm.scan_since)
    await state.update_data(source_id=source_id)
    await safe_answer(callback)
    await show_callback(
        callback,
        "📅 <b>С какой даты сканировать?</b>\n\n"
        f"Источник: <b>{escape_html(source.name)}</b>\n\n"
        "Отправьте дату в формате <code>ДД.ММ.ГГГГ</code>, например "
        "<code>01.12.2026</code>. Будут прочитаны сообщения с этого дня "
        "(включительно). Курсор источника будет сброшен.",
        cancel_keyboard(callbacks.src_scan_menu(source_id)),
    )


@router.callback_query(F.data.startswith("src:scan_until:"))
async def source_scan_until(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    source_id = _int_part(_parts(callback), 2)
    source = await services.sources.get_source(source_id)
    await state.clear()
    await state.set_state(SourceForm.scan_until)
    await state.update_data(source_id=source_id)
    await safe_answer(callback)
    await show_callback(
        callback,
        "📅 <b>По какую дату сканировать?</b>\n\n"
        f"Источник: <b>{escape_html(source.name)}</b>\n\n"
        "Отправьте дату в формате <code>ДД.ММ.ГГГГ</code>, например "
        "<code>02.12.2026</code>. Сообщения позже этого дня читаться не "
        "будут. Курсор источника будет сброшен.",
        cancel_keyboard(callbacks.src_scan_menu(source_id)),
    )


@router.message(SourceForm.scan_since, F.text)
async def source_scan_since_input(
    message: Message, state: FSMContext, services: BotServices
) -> None:
    data = await state.get_data()
    try:
        source_id = int(data.get("source_id", 0))
    except (TypeError, ValueError):
        source_id = 0
    if source_id <= 0:
        await state.clear()
        await message.answer("Состояние ввода устарело. Откройте источник заново.")
        return
    try:
        day = _parse_user_date(message.text or "")
        start, _ = _local_day_bounds(day)
        source = await services.sources.get_source(source_id)
        window = scan_window_from_config(source.config)
        await services.sources.set_scan_range(
            source_id,
            since=start,
            until=window.until,
        )
    except DomainError as exc:
        await message.answer(
            f"⚠️ {escape_html(_scan_save_error(exc))}\n\n"
            "Введите дату ещё раз или нажмите «Отмена».",
            reply_markup=cancel_keyboard(callbacks.src_scan_menu(source_id)),
        )
        return

    await state.clear()
    text, markup = await _source_detail_view(services, source_id)
    await message.answer(
        "✅ <b>Дата начала сохранена.</b>\n"
        "Курсор сброшен — запустите сбор.\n\n"
        f"{text}",
        reply_markup=markup,
    )


@router.message(SourceForm.scan_until, F.text)
async def source_scan_until_input(
    message: Message, state: FSMContext, services: BotServices
) -> None:
    data = await state.get_data()
    try:
        source_id = int(data.get("source_id", 0))
    except (TypeError, ValueError):
        source_id = 0
    if source_id <= 0:
        await state.clear()
        await message.answer("Состояние ввода устарело. Откройте источник заново.")
        return
    try:
        day = _parse_user_date(message.text or "")
        _, end = _local_day_bounds(day)
        source = await services.sources.get_source(source_id)
        window = scan_window_from_config(source.config)
        await services.sources.set_scan_range(
            source_id,
            since=window.since,
            until=end,
        )
    except DomainError as exc:
        await message.answer(
            f"⚠️ {escape_html(_scan_save_error(exc))}\n\n"
            "Введите дату ещё раз или нажмите «Отмена».",
            reply_markup=cancel_keyboard(callbacks.src_scan_menu(source_id)),
        )
        return

    await state.clear()
    text, markup = await _source_detail_view(services, source_id)
    await message.answer(
        "✅ <b>Дата окончания сохранена.</b>\n"
        "Курсор сброшен — запустите сбор.\n\n"
        f"{text}",
        reply_markup=markup,
    )


@router.callback_query(F.data.startswith("src:scan_clear:"))
async def source_scan_clear(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    source_id = _int_part(_parts(callback), 2)
    await state.clear()
    try:
        await services.sources.set_scan_range(
            source_id, since=None, until=None
        )
    except DomainError as exc:
        await safe_answer(callback, _source_error(exc), show_alert=True)
        return
    await safe_answer(callback, "Период сброшен, курсор сброшен")
    text, markup = await _source_detail_view(services, source_id)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:reset_cursor:"))
async def source_reset_cursor(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    source_id = _int_part(_parts(callback), 2)
    await state.clear()
    try:
        await services.sources.reset_context(source_id, delete_jobs=False)
    except DomainError as exc:
        await safe_answer(callback, _source_error(exc), show_alert=True)
        return
    await safe_answer(
        callback,
        "Курсор сброшен. Следующий сбор перечитает выбранный период "
        "или последние сообщения.",
    )
    text, markup = await _source_detail_view(services, source_id)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:reset:"))
async def source_reset(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    source_id = _int_part(_parts(callback), 2)
    item = await _status_of(services, source_id)
    await state.clear()
    await safe_answer(callback)
    text = (
        "🧹 <b>Очистить контекст источника?</b>\n\n"
        f"<b>{escape_html(item.source.name)}</b>\n\n"
        f"Будет удалено найденных предложений: <b>{item.job_count}</b>.\n"
        "Курсор и история ошибок будут сброшены. Следующий сбор сможет "
        "снова найти и уведомить эти сообщения.\n\n"
        "Ключевые слова, период сканирования и сам источник сохраняются."
    )
    await show_callback(
        callback, text, source_reset_confirm_keyboard(source_id)
    )


@router.callback_query(F.data.startswith("src:reset_confirm:"))
async def source_reset_confirm(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    source_id = _int_part(_parts(callback), 2)
    try:
        await services.sources.reset_context(source_id, delete_jobs=True)
    except DomainError as exc:
        await safe_answer(callback, _source_error(exc), show_alert=True)
        return
    await state.clear()
    await safe_answer(
        callback,
        "Найденные предложения удалены, курсор сброшен. Можно запускать сбор.",
    )
    text, markup = await _source_detail_view(services, source_id)
    await show_callback(callback, text, markup)


@router.callback_query(F.data == callbacks.SRC_ADD)
async def source_add(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await safe_answer(callback)
    await show_callback(callback, ADD_HELP_TEXT, source_add_keyboard())


@router.callback_query(F.data == callbacks.SRC_ADD_TELEGRAM)
async def source_add_telegram(
    callback: CallbackQuery, state: FSMContext
) -> None:
    await state.clear()
    await state.set_state(SourceForm.telegram_identifier)
    await safe_answer(callback)
    await show_callback(
        callback,
        "📨 <b>Telegram-источник</b>\n\n"
        "Отправьте @username канала, ссылку вида https://t.me/... или "
        "числовой ID.\n\n"
        "Бот должен иметь доступ к этому диалогу через ваш аккаунт. "
        "Для закрытых чатов используйте «Мои диалоги».",
        cancel_keyboard(callbacks.SRC_ADD),
    )


@router.callback_query(F.data == callbacks.SRC_ADD_RSS)
async def source_add_rss(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(SourceForm.rss_url)
    await safe_answer(callback)
    await show_callback(
        callback,
        "📰 <b>RSS-источник</b>\n\n"
        "Отправьте URL RSS/Atom-ленты, например:\n"
        "<code>https://hh.ru/search/vacancy/rss?text=python</code>\n\n"
        "Поддерживаются публичные фиды hh.ru, Habr Career, "
        "We Work Remotely, Himalayas и другие.",
        cancel_keyboard(callbacks.SRC_ADD),
    )


@router.message(SourceForm.telegram_identifier, F.text)
async def source_telegram_input(
    message: Message, state: FSMContext, services: BotServices
) -> None:
    value = (message.text or "").strip()
    try:
        source = await services.sources.add_telegram(value)
    except DomainError as exc:
        await message.answer(
            f"⚠️ {escape_html(_source_error(exc))}\n\n"
            "Попробуйте другой @username, ссылку или ID.",
            reply_markup=cancel_keyboard(callbacks.SRC_ADD),
        )
        return
    await state.clear()
    await _send_detail(message, services, source)


@router.message(SourceForm.rss_url, F.text)
async def source_rss_input(
    message: Message, state: FSMContext, services: BotServices
) -> None:
    value = (message.text or "").strip()
    try:
        source = await services.sources.add_rss(value)
    except DomainError as exc:
        await message.answer(
            f"⚠️ {escape_html(_source_error(exc))}\n\n"
            "Проверьте, что это http(s)-ссылка на публичную RSS/Atom-ленту.",
            reply_markup=cancel_keyboard(callbacks.SRC_ADD),
        )
        return
    await state.clear()
    await _send_detail(message, services, source)


@router.callback_query(F.data == callbacks.SRC_ADD_REMOTEOK)
async def source_add_remoteok(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    await safe_answer(callback, "Проверяю Remote OK…")
    try:
        source = await services.sources.add_remoteok()
    except DomainError as exc:
        await state.clear()
        text = f"⚠️ {escape_html(_source_error(exc))}\n\n{ADD_HELP_TEXT}"
        await show_callback(callback, text, source_add_keyboard())
        return
    await state.clear()
    text, markup = await _added_view(services, source)
    await show_callback(callback, text, markup)


@router.callback_query(F.data == callbacks.SRC_DIALOGS)
async def source_dialogs(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    await safe_answer(callback, "Загружаю диалоги…")
    try:
        dialogs = await services.sources.list_dialogs(limit=200)
    except DomainError as exc:
        text = f"⚠️ {escape_html(_source_error(exc))}\n\n{ADD_HELP_TEXT}"
        await show_callback(callback, text, source_add_keyboard())
        return

    if not dialogs:
        await state.clear()
        await show_callback(
            callback,
            "🗂 <b>Мои диалоги</b>\n\n"
            "Диалоги не найдены. Проверьте авторизацию Telegram-аккаунта "
            "через scripts/login_telegram.py.",
            source_add_keyboard(),
        )
        return

    await state.clear()
    await state.set_state(DialogsBrowser.browsing)
    await state.update_data(dialogs=dialogs)
    text, markup = _dialogs_view(dialogs, 0)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:dialogs:"))
async def source_dialogs_page(
    callback: CallbackQuery, state: FSMContext
) -> None:
    page = _int_part(_parts(callback), 2)
    data = await state.get_data()
    dialogs = data.get("dialogs")
    if not isinstance(dialogs, list) or not dialogs:
        await safe_answer(
            callback,
            "Список устарел. Нажмите «Мои диалоги» ещё раз.",
            show_alert=True,
        )
        return
    await safe_answer(callback)
    text, markup = _dialogs_view(dialogs, page)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("src:add_dialog:"))
async def source_add_dialog(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    index = _int_part(_parts(callback), 2)
    data = await state.get_data()
    dialogs = data.get("dialogs")
    if not isinstance(dialogs, list) or not 0 <= index < len(dialogs):
        await safe_answer(
            callback,
            "Список устарел. Нажмите «Мои диалоги» ещё раз.",
            show_alert=True,
        )
        return
    dialog = dialogs[index]
    await safe_answer(callback, "Добавляю…")
    try:
        source = await services.sources.add_dialog(dialog)
    except DomainError as exc:
        text = (
            f"⚠️ {escape_html(_source_error(exc))}\n\n"
            "Вернитесь к списку диалогов и выберите другой канал."
        )
        await show_callback(callback, text, source_add_keyboard())
        return
    await state.clear()
    text, markup = await _added_view(services, source)
    await show_callback(callback, text, markup)


__all__ = ["ADD_HELP_TEXT", "router"]
