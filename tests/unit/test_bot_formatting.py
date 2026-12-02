"""Unit tests for bot HTML formatting."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from app.application.dto import CollectionSummary, JobWithSource, SourceFailure
from app.bot.formatting import (
    escape_html,
    format_collection_summary,
    format_datetime_local,
    format_job_card,
    format_job_notification,
    http_url,
    job_status_label,
    job_type_label,
    match_type_label,
    run_status_label,
    source_type_label,
    trigger_label,
    truncate_text,
)
from app.domain.entities import (
    Job,
    JobStatus,
    JobType,
    MatchType,
    RunStatus,
    SourceType,
)
from app.domain.interfaces import JobNotification

_BROKEN_ENTITY = re.compile(
    r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)"
)


def make_job(**overrides) -> Job:
    values = {
        "source_id": 1,
        "title": "Python developer",
        "description": "Remote work",
        "content_hash": "hash-1",
        "url": "https://example.test/jobs/1",
        "published_at": datetime(2026, 12, 1, 10, 30, tzinfo=timezone.utc),
        "job_type": JobType.VACANCY,
        "matched_keywords": ["python", "remote"],
    }
    values.update(overrides)
    return Job(**values)


def make_notification(job: Job | None = None, **overrides) -> JobNotification:
    job = job or make_job()
    values = {
        "job": job,
        "source_name": "Habr Career",
        "source_type": SourceType.RSS,
        "job_type": job.job_type,
    }
    values.update(overrides)
    return JobNotification(**values)


def test_notification_contains_all_required_fields_and_escapes_content() -> None:
    job = make_job(
        title='<b>Senior "Python" & Go</b>',
        description="<script>alert(1)</script> & more",
        matched_keywords=["python", "<tag>"],
    )
    text = format_job_notification(
        make_notification(job, source_name="Habr <Career>")
    )

    for label in (
        "Тип:",
        "Название:",
        "Описание:",
        "Источник:",
        "Дата публикации:",
        "Совпавшие ключевые слова:",
        "Ссылка на оригинал:",
    ):
        assert f"<b>{label}</b>" in text

    assert "Заказ" not in text
    assert "Вакансия" in text
    assert "&lt;b&gt;Senior" in text
    assert "<b>Senior" not in text
    assert "&lt;script&gt;" in text
    assert "<script>" not in text
    assert "&amp; more" in text
    assert "Habr &lt;Career&gt; (RSS)" in text
    assert "&lt;tag&gt;" in text
    assert '<a href="https://example.test/jobs/1">Открыть оригинал</a>' in text
    assert _BROKEN_ENTITY.search(text) is None


def test_order_label_and_missing_date_and_link() -> None:
    job = make_job(
        job_type=JobType.ORDER,
        published_at=None,
        url=None,
        matched_keywords=[],
    )
    text = format_job_notification(make_notification(job))

    assert "<b>Тип:</b> Заказ" in text
    assert "<b>Дата публикации:</b> —" in text
    assert "<b>Ссылка на оригинал:</b> —" in text
    assert "<b>Совпавшие ключевые слова:</b> —" in text
    assert "<a href=" not in text


def test_non_http_link_is_not_rendered_as_anchor() -> None:
    job = make_job(url="javascript:alert(1)")
    text = format_job_notification(make_notification(job))

    assert "<a href=" not in text
    assert "<b>Ссылка на оригинал:</b> —" in text
    assert http_url("javascript:alert(1)") is None
    assert http_url("https://example.test/x") == "https://example.test/x"
    assert http_url("ftp://example.test/x") is None
    assert http_url(None) is None


def test_description_truncation_does_not_split_html_entities() -> None:
    job = make_job(description="&" * 300)
    text = format_job_notification(
        make_notification(job), max_description_chars=50
    )

    assert _BROKEN_ENTITY.search(text) is None
    assert text.count("&amp;") == 49
    assert "&" * 100 not in text
    description_line = next(
        line for line in text.splitlines() if line.startswith("<b>Описание:")
    )
    assert description_line.endswith("…")
    assert len(description_line) < 500


def test_job_card_contains_status_and_uses_custom_truncation() -> None:
    job = make_job(
        status=JobStatus.VIEWED,
        description="x" * 100,
        matched_keywords=["python"],
    )
    text = format_job_card(
        JobWithSource(
            job=job,
            source_name="Remote <OK>",
            source_type=SourceType.REMOTEOK,
        ),
        max_description_chars=20,
    )

    assert "<b>Тип:</b> Вакансия" in text
    assert "<b>Источник:</b> Remote &lt;OK&gt; (Remote OK)" in text
    assert "<b>Статус:</b> Просмотрено" in text
    assert "<b>Совпавшие ключевые слова:</b> python" in text
    assert "x" * 100 not in text
    assert "…" in text


def test_summary_is_factual_and_limits_failures() -> None:
    started = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    summary = CollectionSummary(
        trigger="schedule",
        started_at=started,
        finished_at=started + timedelta(seconds=65),
        sources_total=8,
        sources_ok=5,
        sources_failed=3,
        items_fetched=17,
        items_new=4,
        notifications_sent=2,
        failures=[
            SourceFailure(
                source_id=index,
                source_name=f"<source {index}>",
                error=f"boom & {index}",
            )
            for index in range(7)
        ],
    )
    text = format_collection_summary(summary)

    assert "Сбор завершён" in text
    assert "<b>Триггер:</b> По расписанию" in text
    assert "<b>Длительность:</b> 1 мин 05 с" in text
    assert "успешно 5, ошибок 3, всего 8" in text
    assert "17" in text and "4" in text and "2" in text
    assert "<source 0>" not in text
    assert "&lt;source 0&gt;" in text
    assert "boom &amp; 0" in text
    assert "source 4" in text
    assert "source 5" not in text
    assert "…и ещё 2" in text
    assert _BROKEN_ENTITY.search(text) is None


def test_datetime_helpers() -> None:
    assert format_datetime_local(None) == "—"
    utc_value = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    assert (
        format_datetime_local(utc_value, tz=timezone.utc)
        == "01.12.2026 12:00"
    )
    assert format_datetime_local(
        utc_value.replace(tzinfo=None), tz=timezone.utc
    ) == "01.12.2026 12:00"
    assert format_datetime_local(utc_value) == utc_value.astimezone().strftime(
        "%d.%m.%Y %H:%M"
    )


def test_labels_and_simple_helpers() -> None:
    assert source_type_label(SourceType.TELEGRAM) == "Telegram"
    assert source_type_label("rss") == "RSS"
    assert source_type_label(SourceType.REMOTEOK) == "Remote OK"
    assert job_type_label(JobType.VACANCY) == "Вакансия"
    assert job_type_label("order") == "Заказ"
    assert job_status_label(JobStatus.NEW) == "Новое"
    assert run_status_label(RunStatus.PARTIAL) == "частично"
    assert trigger_label("manual") == "Ручной"
    assert match_type_label(MatchType.PHRASE) == "фраза"
    assert truncate_text("abcdef", 3) == "ab…"
    assert truncate_text("abc", 10) == "abc"
    assert escape_html("<x>&") == "&lt;x&gt;&amp;"
