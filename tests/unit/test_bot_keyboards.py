"""Unit tests for inline keyboards and callback-data budgets."""

from __future__ import annotations

from datetime import datetime, timezone

from app.application.dto import JobWithSource, SourceStatus
from app.bot import callbacks
from app.bot.keyboards import (
    dialogs_keyboard,
    job_card_keyboard,
    keyword_delete_confirm_keyboard,
    keyword_group_keyboard,
    keyword_match_type_keyboard,
    keyword_scope_keyboard,
    keywords_menu_keyboard,
    main_menu_keyboard,
    search_keyboard,
    settings_keyboard,
    source_add_keyboard,
    source_delete_confirm_keyboard,
    source_detail_keyboard,
    sources_list_keyboard,
    stats_keyboard,
)
from app.bot.keyboards.common import confirm_keyboard
from app.domain.entities import (
    AppSettings,
    Job,
    JobType,
    Keyword,
    KeywordGroup,
    MatchType,
    Source,
    SourceType,
)
from app.domain.interfaces import DialogInfo

BIG_ID = 9_000_000_000_000_000_000


def all_buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


def make_source(**overrides) -> Source:
    values = {
        "id": BIG_ID,
        "name": "Habr Career",
        "source_type": SourceType.RSS,
        "identifier": "https://example.test/feed.xml",
    }
    values.update(overrides)
    return Source(**values)


def make_group(**overrides) -> KeywordGroup:
    values = {
        "id": BIG_ID,
        "name": "Python backend",
        "is_active": True,
        "source_ids": [],
    }
    values.update(overrides)
    return KeywordGroup(**values)


def make_job() -> Job:
    return Job(
        id=BIG_ID,
        source_id=BIG_ID,
        title="Python developer",
        description="Remote",
        content_hash="hash",
        url="https://example.test/job/1",
        published_at=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
        job_type=JobType.VACANCY,
        matched_keywords=["python"],
    )


def representative_markups():
    source = make_source()
    group = make_group()
    include = Keyword(
        id=BIG_ID,
        group_id=BIG_ID,
        value="python",
        match_type=MatchType.WORD,
    )
    exclude = Keyword(
        id=BIG_ID - 1,
        group_id=BIG_ID,
        value="senior",
        match_type=MatchType.SUBSTRING,
        is_excluded=True,
    )
    status = SourceStatus(source=source, job_count=12)
    dialog = DialogInfo(
        identifier="@channel",
        title="Channel",
        dialog_type="channel",
        entity_id=BIG_ID,
    )
    job_with_source = JobWithSource(
        job=make_job(), source_name=source.name, source_type=source.source_type
    )
    return [
        main_menu_keyboard(),
        search_keyboard(),
        sources_list_keyboard([status], 1, has_next=True),
        source_detail_keyboard(source),
        source_delete_confirm_keyboard(BIG_ID),
        source_add_keyboard(),
        dialogs_keyboard([(BIG_ID, dialog)], 0, has_next=True),
        keywords_menu_keyboard([group], 0, has_next=True),
        keyword_group_keyboard(group, [include], [exclude]),
        keyword_match_type_keyboard(BIG_ID, excluded=False),
        keyword_delete_confirm_keyboard(BIG_ID),
        keyword_scope_keyboard(group, [source], {BIG_ID}),
        job_card_keyboard(
            job_with_source, "new", BIG_ID, has_prev=True, has_next=True
        ),
        stats_keyboard(),
        settings_keyboard(AppSettings(interval_minutes=30)),
        confirm_keyboard("x:confirm:1", "x:cancel:1"),
    ]


def test_main_menu_has_all_sections() -> None:
    texts = [button.text for button in all_buttons(main_menu_keyboard())]
    assert len(texts) == 7
    assert "🔎 Поиск" in texts
    assert "📡 Источники" in texts
    assert "🔑 Ключевые слова" in texts
    assert "🆕 Предложения" in texts
    assert "🕘 История" in texts
    assert "📊 Статистика" in texts
    assert "⚙️ Настройки" in texts


def test_callback_data_fits_telegram_limit_for_representative_ids() -> None:
    for markup in representative_markups():
        for button in all_buttons(markup):
            if button.callback_data is None:
                assert button.url is not None
                continue
            assert len(button.callback_data.encode("utf-8")) <= callbacks.MAX_CALLBACK_BYTES
            assert button.callback_data
            assert len(button.text) <= 64


def test_source_list_pagination() -> None:
    status = SourceStatus(source=make_source(), job_count=0)
    first_page = all_buttons(
        sources_list_keyboard([status], 0, has_next=True)
    )
    texts = [button.text for button in first_page]
    callback_values = [button.callback_data for button in first_page]

    assert "‹ Назад" not in texts
    assert "Вперёд ›" in texts
    assert callbacks.src_list(1) in callback_values

    second_page = all_buttons(sources_list_keyboard([status], 1, has_next=True))
    second_texts = [button.text for button in second_page]
    second_values = [button.callback_data for button in second_page]
    assert "‹ Назад" in second_texts
    assert "Вперёд ›" in second_texts
    assert callbacks.src_list(0) in second_values
    assert callbacks.src_list(2) in second_values


def test_keyword_list_pagination() -> None:
    group = make_group()
    page = all_buttons(keywords_menu_keyboard([group], 2, has_next=False))
    texts = [button.text for button in page]
    values = [button.callback_data for button in page]

    assert "‹ Назад" in texts
    assert "Вперёд ›" not in texts
    assert callbacks.kw_list(1) in values
    assert callbacks.kw_view(BIG_ID) in values


def test_source_detail_offers_type_switch_and_destructive_confirmation() -> None:
    vacancy = all_buttons(source_detail_keyboard(make_source()))
    vacancy_values = [button.callback_data for button in vacancy]
    assert callbacks.src_toggle(BIG_ID) in vacancy_values
    assert callbacks.src_check(BIG_ID) in vacancy_values
    assert callbacks.src_job_type(BIG_ID, JobType.ORDER) in vacancy_values
    assert callbacks.src_delete(BIG_ID) in vacancy_values

    order = make_source(job_type=JobType.ORDER)
    order_values = [
        button.callback_data for button in all_buttons(source_detail_keyboard(order))
    ]
    assert callbacks.src_job_type(BIG_ID, JobType.VACANCY) in order_values


def test_job_card_open_button_is_only_added_for_http_urls() -> None:
    source = make_source()
    item = JobWithSource(
        job=make_job(), source_name=source.name, source_type=source.source_type
    )
    buttons = all_buttons(
        job_card_keyboard(item, "new", 0, has_prev=False, has_next=True)
    )
    url_buttons = [button for button in buttons if button.url]
    assert len(url_buttons) == 1
    assert url_buttons[0].url == "https://example.test/job/1"
    assert url_buttons[0].text == "🔗 Открыть"

    broken = JobWithSource(
        job=make_job(), source_name=source.name, source_type=source.source_type
    )
    broken.job.url = "javascript:alert(1)"
    broken_buttons = all_buttons(
        job_card_keyboard(broken, "new", 0, has_prev=False, has_next=True)
    )
    assert not [button for button in broken_buttons if button.url]


def test_dialog_keyboard_carries_short_safe_indices() -> None:
    dialogs = [
        (
            index,
            DialogInfo(
                identifier=f"@channel{index}",
                title=f"Channel {index}",
                dialog_type="channel",
                entity_id=index,
            ),
        )
        for index in range(8)
    ]
    buttons = all_buttons(dialogs_keyboard(dialogs, 0, has_next=True))
    add_buttons = [
        button
        for button in buttons
        if button.callback_data and button.callback_data.startswith("src:add_dialog:")
    ]
    assert len(add_buttons) == 8
    assert add_buttons[0].callback_data == callbacks.src_add_dialog(0)
    assert len(add_buttons[0].callback_data.encode("utf-8")) < 20
