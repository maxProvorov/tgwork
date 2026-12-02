"""Keyword group screens and text-input flows."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.bot import callbacks
from app.bot.formatting import escape_html, match_type_label, truncate_text
from app.bot.keyboards import (
    cancel_keyboard,
    keyword_delete_confirm_keyboard,
    keyword_group_keyboard,
    keyword_match_type_keyboard,
    keyword_scope_keyboard,
    keywords_menu_keyboard,
)
from app.bot.keyboards.keywords import GROUP_PAGE_SIZE
from app.bot.services import BotServices
from app.bot.states import KeywordForm, KeywordGroupForm
from app.bot.ui import safe_answer, short_error, show_callback
from app.domain.entities import Keyword, KeywordGroup, MatchType, Source
from app.domain.errors import ConflictError, DomainError, NotFoundError, ValidationError

# Keep the inline keyboard below Telegram's 100-button limit even for groups
# with a very large number of keywords.
_MAX_INCLUDE_BUTTONS = 30
_MAX_EXCLUDE_BUTTONS = 15

router = Router(name="keywords")


def _parts(callback: CallbackQuery) -> list[str]:
    return (callback.data or "").split(":")


def _int_part(parts: list[str], index: int) -> int:
    try:
        return int(parts[index])
    except (IndexError, ValueError) as exc:
        raise ValidationError("Некорректные данные кнопки") from exc


def _keyword_error(exc: BaseException) -> str:
    if isinstance(exc, ConflictError):
        return "Такое название или слово уже существует."
    if isinstance(exc, ValidationError):
        return f"Проверьте значение: {short_error(exc, 250)}"
    if isinstance(exc, NotFoundError):
        return "Группа или слово не найдены. Откройте раздел заново."
    return f"Не удалось выполнить действие: {short_error(exc, 250)}"


def _words_section(title: str, words: list[Keyword], limit: int) -> list[str]:
    lines = [f"<b>{title} ({len(words)}):</b>"]
    if not words:
        lines.append("—")
        return lines
    for keyword in words[:limit]:
        lines.append(
            f"• <code>{escape_html(truncate_text(keyword.value, 60))}</code> — "
            f"{escape_html(match_type_label(keyword.match_type))}"
        )
    if len(words) > limit:
        lines.append(f"…и ещё {len(words) - limit}")
    return lines


def _group_list_item(group: KeywordGroup, include: int, exclude: int) -> str:
    mark = "✅" if group.is_active else "⏸"
    words = f"{include + exclude} слов"
    details = f"{include} вкл., {exclude} искл."
    return (
        f"{mark} <b>{escape_html(group.name)}</b> — {words} ({details})"
    )


async def _group_detail_view(
    services: BotServices, group_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    group = await services.keywords.get_group(group_id)
    words = await services.keywords.list_keywords(group_id)
    include = [word for word in words if not word.is_excluded]
    exclude = [word for word in words if word.is_excluded]

    status = "✅ активна" if group.is_active else "⏸ выключена"
    scope = (
        f"ограничена ({len(group.source_ids)} ист.)"
        if group.source_ids
        else "все источники"
    )
    lines = [
        f"🔑 <b>{escape_html(group.name)}</b> · {status}",
        f"<b>Источники:</b> {scope}",
        "",
    ]
    lines.extend(_words_section("Включённые слова", include, _MAX_INCLUDE_BUTTONS))
    lines.append("")
    lines.extend(_words_section("Исключения", exclude, _MAX_EXCLUDE_BUTTONS))
    if not include:
        lines.append("")
        lines.append(
            "Добавьте хотя бы одно включаемое слово — иначе группа ничего "
            "не находит."
        )

    return "\n".join(lines), keyword_group_keyboard(
        group,
        include[:_MAX_INCLUDE_BUTTONS],
        exclude[:_MAX_EXCLUDE_BUTTONS],
    )


async def _groups_view(
    services: BotServices, page: int
) -> tuple[str, InlineKeyboardMarkup]:
    groups = await services.keywords.list_groups()
    if not groups:
        return (
            "🔑 <b>Ключевые слова</b>\n\n"
            "Пока нет групп. Создайте группу — например, «Python backend» — "
            "и добавьте в неё слова для поиска.",
            keywords_menu_keyboard([], 0, has_next=False),
        )

    total = len(groups)
    max_page = max(0, (total - 1) // GROUP_PAGE_SIZE)
    page = min(max(0, page), max_page)
    start = page * GROUP_PAGE_SIZE
    visible = groups[start : start + GROUP_PAGE_SIZE]

    lines = [f"🔑 <b>Ключевые слова</b> · {total}"]
    if total > GROUP_PAGE_SIZE:
        lines.append(f"Страница {page + 1} из {max_page + 1}")
    lines.append("")
    for number, group in enumerate(visible, start=start + 1):
        group_id = group.id or 0
        words = await services.keywords.list_keywords(group_id)
        include = sum(1 for word in words if not word.is_excluded)
        exclude = len(words) - include
        lines.append(f"{number}. {_group_list_item(group, include, exclude)}")

    has_next = (page + 1) * GROUP_PAGE_SIZE < total
    return "\n".join(lines), keywords_menu_keyboard(
        visible, page, has_next=has_next
    )


async def _send_group_detail(
    message: Message, services: BotServices, group_id: int, *, prefix: str = ""
) -> None:
    text, markup = await _group_detail_view(services, group_id)
    await message.answer(f"{prefix}{text}", reply_markup=markup)


def _scope_selected(group: KeywordGroup, sources: list[Source]) -> set[int]:
    all_ids = {source.id or 0 for source in sources}
    if group.source_ids:
        return {source_id for source_id in group.source_ids if source_id in all_ids}
    return all_ids


def _scope_view(
    group: KeywordGroup, sources: list[Source]
) -> tuple[str, InlineKeyboardMarkup]:
    all_ids = {source.id or 0 for source in sources}
    selected = _scope_selected(group, sources)
    text = (
        "📡 <b>Источники группы</b>\n\n"
        f"Группа: <b>{escape_html(group.name)}</b>\n"
        f"Отмечено: <b>{len(selected)}</b> из <b>{len(sources)}</b>\n\n"
        "Пустой набор означает «все источники». Кнопка «Все источники» "
        "сбрасывает ограничение."
    )
    if selected == all_ids and group.source_ids:
        text += "\n\nСейчас выбраны все доступные источники."
    return text, keyword_scope_keyboard(group, sources, selected)


@router.callback_query(F.data == callbacks.MENU_KEYWORDS)
async def menu_keywords(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    await state.clear()
    await safe_answer(callback)
    text, markup = await _groups_view(services, 0)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("kw:list:"))
async def keyword_list(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    page = _int_part(_parts(callback), 2)
    await state.clear()
    await safe_answer(callback)
    text, markup = await _groups_view(services, page)
    await show_callback(callback, text, markup)


@router.callback_query(F.data == callbacks.KW_NEW)
async def keyword_new(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(KeywordGroupForm.creating)
    await safe_answer(callback)
    await show_callback(
        callback,
        "➕ <b>Новая группа</b>\n\n"
        "Отправьте название группы (до 200 символов), например "
        "«Python backend» или «Дизайн».",
        cancel_keyboard(callbacks.kw_list(0)),
    )


@router.message(KeywordGroupForm.creating, F.text)
async def keyword_group_create_input(
    message: Message, state: FSMContext, services: BotServices
) -> None:
    name = (message.text or "").strip()
    try:
        group = await services.keywords.create_group(name)
    except DomainError as exc:
        await message.answer(
            f"⚠️ {escape_html(_keyword_error(exc))}",
            reply_markup=cancel_keyboard(callbacks.kw_list(0)),
        )
        return
    await state.clear()
    if group.id is None:
        await message.answer("Группа создана.")
        return
    await _send_group_detail(message, services, group.id, prefix="✅ <b>Группа создана.</b>\n\n")


@router.callback_query(F.data.startswith("kw:view:"))
async def keyword_view(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    group_id = _int_part(_parts(callback), 2)
    await state.clear()
    await safe_answer(callback)
    text, markup = await _group_detail_view(services, group_id)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("kw:toggle:"))
async def keyword_toggle(callback: CallbackQuery, services: BotServices) -> None:
    group_id = _int_part(_parts(callback), 2)
    try:
        group = await services.keywords.toggle_group(group_id)
    except DomainError as exc:
        await safe_answer(callback, _keyword_error(exc), show_alert=True)
        return
    await safe_answer(
        callback, "Группа включена" if group.is_active else "Группа выключена"
    )
    text, markup = await _group_detail_view(services, group_id)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("kw:rename:"))
async def keyword_rename(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    group_id = _int_part(_parts(callback), 2)
    group = await services.keywords.get_group(group_id)
    await state.clear()
    await state.set_state(KeywordGroupForm.renaming)
    await state.update_data(group_id=group_id)
    await safe_answer(callback)
    await show_callback(
        callback,
        "✏️ <b>Переименование группы</b>\n\n"
        f"Текущее название: <b>{escape_html(group.name)}</b>\n"
        "Отправьте новое название (до 200 символов).",
        cancel_keyboard(callbacks.kw_view(group_id)),
    )


@router.message(KeywordGroupForm.renaming, F.text)
async def keyword_group_rename_input(
    message: Message, state: FSMContext, services: BotServices
) -> None:
    data = await state.get_data()
    try:
        group_id = int(data.get("group_id", 0))
    except (TypeError, ValueError):
        group_id = 0
    if group_id <= 0:
        await state.clear()
        await message.answer(
            "Состояние ввода устарело. Откройте раздел «Ключевые слова» заново."
        )
        return
    try:
        group = await services.keywords.rename_group(
            group_id, (message.text or "").strip()
        )
    except DomainError as exc:
        await message.answer(
            f"⚠️ {escape_html(_keyword_error(exc))}",
            reply_markup=cancel_keyboard(callbacks.kw_view(group_id)),
        )
        return
    await state.clear()
    if group.id is None:
        await message.answer("Группа переименована.")
        return
    await _send_group_detail(
        message, services, group.id, prefix="✅ <b>Группа переименована.</b>\n\n"
    )


@router.callback_query(F.data.startswith("kw:delete:"))
async def keyword_delete(callback: CallbackQuery, services: BotServices) -> None:
    group_id = _int_part(_parts(callback), 2)
    group = await services.keywords.get_group(group_id)
    await safe_answer(callback)
    text = (
        "🗑 <b>Удалить группу?</b>\n\n"
        f"<b>{escape_html(group.name)}</b>\n\n"
        "Все слова этой группы будут удалены. Это действие нельзя отменить."
    )
    await show_callback(
        callback, text, keyword_delete_confirm_keyboard(group_id)
    )


@router.callback_query(F.data.startswith("kw:delete_confirm:"))
async def keyword_delete_confirm(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    group_id = _int_part(_parts(callback), 2)
    try:
        await services.keywords.delete_group(group_id)
    except DomainError as exc:
        await safe_answer(callback, _keyword_error(exc), show_alert=True)
        return
    await state.clear()
    await safe_answer(callback, "Группа удалена")
    text, markup = await _groups_view(services, 0)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("kw:add:"))
async def keyword_add(callback: CallbackQuery, services: BotServices) -> None:
    parts = _parts(callback)
    group_id = _int_part(parts, 2)
    excluded = parts[3] == "1" if len(parts) > 3 else False
    group = await services.keywords.get_group(group_id)
    await safe_answer(callback)
    action = "исключить" if excluded else "включить"
    text = (
        f"➕ <b>Новое слово</b>\n\n"
        f"Группа: <b>{escape_html(group.name)}</b>\n"
        f"Действие: {action}\n\n"
        "Выберите, как сравнивать слово с текстом:\n"
        "• <b>Слово целиком</b> — отдельное слово, без учёта регистра;\n"
        "• <b>Фраза</b> — последовательность слов с гибкими пробелами;\n"
        "• <b>Подстрока</b> — точная часть строки (может срабатывать чаще)."
    )
    await show_callback(
        callback, text, keyword_match_type_keyboard(group_id, excluded=excluded)
    )


@router.callback_query(F.data.startswith("kw:mode:"))
async def keyword_mode(
    callback: CallbackQuery, state: FSMContext, services: BotServices
) -> None:
    parts = _parts(callback)
    group_id = _int_part(parts, 2)
    excluded = parts[3] == "1" if len(parts) > 3 else False
    raw_mode = parts[4] if len(parts) > 4 else ""
    try:
        match_type = MatchType(raw_mode)
    except ValueError as exc:
        raise ValidationError("Неизвестный режим сравнения") from exc

    group = await services.keywords.get_group(group_id)
    await state.clear()
    await state.set_state(KeywordForm.value)
    await state.update_data(
        group_id=group_id,
        excluded=excluded,
        match_type=match_type.value,
    )
    await safe_answer(callback)
    action = "исключение" if excluded else "включение"
    await show_callback(
        callback,
        "✏️ <b>Новое слово</b>\n\n"
        f"Группа: <b>{escape_html(group.name)}</b>\n"
        f"Действие: {action}\n"
        f"Режим: <b>{escape_html(match_type_label(match_type))}</b>\n\n"
        "Отправьте одно слово или фразу (до 200 символов).",
        cancel_keyboard(callbacks.kw_view(group_id)),
    )


@router.message(KeywordForm.value, F.text)
async def keyword_value_input(
    message: Message, state: FSMContext, services: BotServices
) -> None:
    data = await state.get_data()
    try:
        group_id = int(data.get("group_id", 0))
        excluded = bool(data.get("excluded", False))
        match_type = MatchType(str(data.get("match_type", MatchType.WORD.value)))
    except (TypeError, ValueError):
        await state.clear()
        await message.answer("Состояние ввода устарело. Откройте группу заново.")
        return
    if group_id <= 0:
        await state.clear()
        await message.answer("Состояние ввода устарело. Откройте группу заново.")
        return

    value = (message.text or "").strip()
    try:
        await services.keywords.add_keyword(
            group_id,
            value,
            match_type=match_type,
            is_excluded=excluded,
        )
    except DomainError as exc:
        await message.answer(
            f"⚠️ {escape_html(_keyword_error(exc))}",
            reply_markup=cancel_keyboard(callbacks.kw_view(group_id)),
        )
        return

    await state.clear()
    prefix = (
        "✅ <b>Исключение добавлено.</b>\n\n"
        if excluded
        else "✅ <b>Слово добавлено.</b>\n\n"
    )
    await _send_group_detail(message, services, group_id, prefix=prefix)


@router.callback_query(F.data.startswith("kw:delete_word:"))
async def keyword_delete_word(
    callback: CallbackQuery, services: BotServices
) -> None:
    parts = _parts(callback)
    group_id = _int_part(parts, 2)
    keyword_id = _int_part(parts, 3)
    try:
        await services.keywords.delete_keyword(keyword_id)
    except DomainError as exc:
        await safe_answer(callback, _keyword_error(exc), show_alert=True)
        return
    await safe_answer(callback, "Слово удалено")
    text, markup = await _group_detail_view(services, group_id)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("kw:scope:"))
async def keyword_scope(
    callback: CallbackQuery, services: BotServices
) -> None:
    group_id = _int_part(_parts(callback), 2)
    group = await services.keywords.get_group(group_id)
    sources = await services.sources.list_sources()
    await safe_answer(callback)
    if not sources:
        await show_callback(
            callback,
            "📡 <b>Источники группы</b>\n\n"
            "Источников ещё нет. Сначала добавьте хотя бы один в разделе "
            "«Источники».",
            keyword_scope_keyboard(group, [], set()),
        )
        return
    text, markup = _scope_view(group, sources)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("kw:scope_toggle:"))
async def keyword_scope_toggle(
    callback: CallbackQuery, services: BotServices
) -> None:
    parts = _parts(callback)
    group_id = _int_part(parts, 2)
    source_id = _int_part(parts, 3)
    group = await services.keywords.get_group(group_id)
    sources = await services.sources.list_sources()
    all_ids = {source.id or 0 for source in sources}
    if source_id not in all_ids:
        await safe_answer(callback, "Источник не найден", show_alert=True)
        return

    selected = _scope_selected(group, sources)
    selected.symmetric_difference_update({source_id})
    note: str | None = None
    if not selected:
        new_ids: list[int] = []
        note = "Пустой набор означает «все источники»."
    elif selected == all_ids:
        new_ids = []
    else:
        new_ids = sorted(selected)

    try:
        await services.keywords.set_group_sources(group_id, new_ids)
    except DomainError as exc:
        await safe_answer(callback, _keyword_error(exc), show_alert=True)
        return
    await safe_answer(callback, note or "Сохранено")
    group = await services.keywords.get_group(group_id)
    sources = await services.sources.list_sources()
    text, markup = _scope_view(group, sources)
    await show_callback(callback, text, markup)


@router.callback_query(F.data.startswith("kw:scope_all:"))
async def keyword_scope_all(
    callback: CallbackQuery, services: BotServices
) -> None:
    group_id = _int_part(_parts(callback), 2)
    group = await services.keywords.get_group(group_id)
    try:
        await services.keywords.set_group_sources(group_id, [])
    except DomainError as exc:
        await safe_answer(callback, _keyword_error(exc), show_alert=True)
        return
    await safe_answer(callback, "Выбраны все источники")
    group = await services.keywords.get_group(group_id)
    sources = await services.sources.list_sources()
    text, markup = _scope_view(group, sources)
    await show_callback(callback, text, markup)


__all__ = ["router"]
