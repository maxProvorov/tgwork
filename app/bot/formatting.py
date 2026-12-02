"""Telegram HTML rendering for notifications and bot screens.

All user-controlled values (titles, descriptions, source names, errors and
keywords) are escaped before they are placed into HTML.  Truncation is applied
to the *plain* text before escaping, so an ``&`` entity can never be cut in
half.
"""

from __future__ import annotations

import html
from datetime import datetime, tzinfo
from urllib.parse import urlsplit

from app.application.dto import CollectionSummary, JobWithSource
from app.domain.entities import (
    JobStatus,
    JobType,
    MatchType,
    RunStatus,
    SourceType,
    ensure_utc,
)
from app.domain.interfaces import JobNotification

_MISSING = "—"
_DEFAULT_DESCRIPTION = 700


def escape_html(value: object) -> str:
    """Escape a value for use in HTML text.

    Quotes do not need escaping outside attributes and Telegram only promises
    support for the basic entities, so this uses ``quote=False``.  Attributes
    (links) are escaped separately with ``quote=True``.
    """

    return html.escape("" if value is None else str(value), quote=False)


def truncate_text(value: object, limit: int) -> str:
    """Shorten plain text to ``limit`` characters including the ellipsis.

    The result is *not* escaped yet; callers escape it afterwards.  This order
    is important: truncating escaped HTML could split ``&amp;`` or a tag.
    """

    text = ("" if value is None else str(value)).strip()
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit == 1:
        return "…"
    return text[: limit - 1].rstrip() + "…"


def escape_and_truncate(
    value: object, limit: int, *, quote: bool = False
) -> str:
    """Truncate plain text first, then escape it for HTML."""

    return html.escape(truncate_text(value, limit), quote=quote)


def http_url(value: str | None) -> str | None:
    """Return a clean http(s) URL or ``None``.

    Only http/https links are rendered as anchors; ``javascript:`` and other
    schemes are shown as ordinary text / omitted.
    """

    if not value:
        return None
    url = str(value).strip()
    if not url or any(char.isspace() for char in url):
        return None
    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return None
    return url


def source_type_label(value: SourceType | str) -> str:
    raw = value.value if isinstance(value, SourceType) else str(value)
    labels = {
        SourceType.TELEGRAM.value: "Telegram",
        SourceType.REMOTEOK.value: "Remote OK",
        SourceType.RSS.value: "RSS",
    }
    return labels.get(raw.strip().lower(), raw.strip() or _MISSING)


def job_type_label(value: JobType | str) -> str:
    raw = value.value if isinstance(value, JobType) else str(value)
    labels = {
        JobType.VACANCY.value: "Вакансия",
        JobType.ORDER.value: "Заказ",
    }
    return labels.get(raw.strip().lower(), raw.strip() or _MISSING)


def match_type_label(value: MatchType | str) -> str:
    raw = value.value if isinstance(value, MatchType) else str(value)
    labels = {
        MatchType.WORD.value: "слово",
        MatchType.PHRASE.value: "фраза",
        MatchType.SUBSTRING.value: "подстрока",
    }
    return labels.get(raw.strip().lower(), raw.strip() or _MISSING)


def job_status_label(value: JobStatus | str) -> str:
    raw = value.value if isinstance(value, JobStatus) else str(value)
    labels = {
        JobStatus.NEW.value: "Новое",
        JobStatus.VIEWED.value: "Просмотрено",
        JobStatus.ARCHIVED.value: "В архиве",
    }
    return labels.get(raw.strip().lower(), raw.strip() or _MISSING)


def run_status_label(value: RunStatus | str) -> str:
    raw = value.value if isinstance(value, RunStatus) else str(value)
    labels = {
        RunStatus.SUCCESS.value: "успешно",
        RunStatus.ERROR.value: "ошибка",
        RunStatus.PARTIAL.value: "частично",
        RunStatus.SKIPPED.value: "пропущено",
    }
    return labels.get(raw.strip().lower(), raw.strip() or _MISSING)


def trigger_label(value: str) -> str:
    labels = {
        "manual": "Ручной",
        "schedule": "По расписанию",
        "startup": "При запуске",
    }
    raw = (value or "").strip()
    return labels.get(raw.lower(), raw or _MISSING)


def format_duration(seconds: float) -> str:
    try:
        seconds = max(0.0, float(seconds))
    except (TypeError, ValueError):
        return _MISSING
    if seconds < 60:
        return f"{seconds:.1f} с"
    total = int(round(seconds))
    minutes, remainder = divmod(total, 60)
    return f"{minutes} мин {remainder:02d} с"


def format_datetime_local(
    value: datetime | None, *, tz: tzinfo | None = None
) -> str:
    """Format a datetime in local time (``—`` when missing).

    Naive values are treated as UTC by :func:`ensure_utc`.  The optional
    ``tz`` argument is mostly useful in tests; production uses the system
    local timezone.
    """

    normalized = ensure_utc(value) if isinstance(value, datetime) else None
    if normalized is None:
        return _MISSING
    local = normalized.astimezone(tz) if tz is not None else normalized.astimezone()
    return local.strftime("%d.%m.%Y %H:%M")


def _keywords_line(values: list[str] | None, *, limit: int = 300) -> str:
    if not values:
        return _MISSING
    joined = truncate_text(", ".join(str(value) for value in values), limit)
    return joined or _MISSING


def format_job_notification(
    notification: JobNotification, *, max_description_chars: int = _DEFAULT_DESCRIPTION
) -> str:
    """Render the notification message shown for a matching job."""

    job = notification.job
    source_name = escape_html((notification.source_name or "").strip() or _MISSING)
    type_label = escape_html(source_type_label(notification.source_type))

    lines = [
        f"<b>Тип:</b> {escape_html(job_type_label(notification.job_type))}",
        f"<b>Название:</b> {escape_html((job.title or '').strip()) or _MISSING}",
        (
            "<b>Описание:</b> "
            f"{escape_and_truncate(job.description, max_description_chars) or _MISSING}"
        ),
        f"<b>Источник:</b> {source_name} ({type_label})",
        f"<b>Дата публикации:</b> {format_datetime_local(job.published_at)}",
        (
            "<b>Совпавшие ключевые слова:</b> "
            f"{escape_html(_keywords_line(job.matched_keywords))}"
        ),
    ]

    link = http_url(job.url)
    if link is not None:
        lines.append(
            "<b>Ссылка на оригинал:</b> "
            f'<a href="{html.escape(link, quote=True)}">Открыть оригинал</a>'
        )
    else:
        lines.append("<b>Ссылка на оригинал:</b> —")

    return "\n".join(lines)


def format_job_card(
    job_with_source: JobWithSource, *, max_description_chars: int = 500
) -> str:
    """Render one job for the browsing screens (new offers / history)."""

    job = job_with_source.job
    source_name = escape_html(
        (job_with_source.source_name or "").strip() or _MISSING
    )
    type_label = escape_html(source_type_label(job_with_source.source_type))

    lines = [
        f"<b>Тип:</b> {escape_html(job_type_label(job.job_type))}",
        f"<b>Название:</b> {escape_html((job.title or '').strip()) or _MISSING}",
        (
            "<b>Описание:</b> "
            f"{escape_and_truncate(job.description, max_description_chars) or _MISSING}"
        ),
        f"<b>Источник:</b> {source_name} ({type_label})",
        f"<b>Дата публикации:</b> {format_datetime_local(job.published_at)}",
        (
            "<b>Совпавшие ключевые слова:</b> "
            f"{escape_html(_keywords_line(job.matched_keywords))}"
        ),
        f"<b>Статус:</b> {escape_html(job_status_label(job.status))}",
    ]
    return "\n".join(lines)


def format_collection_summary(summary: CollectionSummary) -> str:
    """Render the summary sent after a collection run."""

    lines = [
        "📊 <b>Сбор завершён</b>",
        f"<b>Триггер:</b> {escape_html(trigger_label(summary.trigger))}",
        f"<b>Длительность:</b> {format_duration(summary.duration_seconds)}",
        (
            "<b>Источники:</b> "
            f"успешно {summary.sources_ok}, ошибок {summary.sources_failed}, "
            f"всего {summary.sources_total}"
        ),
        (
            "<b>Получено:</b> "
            f"{summary.items_fetched} · <b>новых:</b> {summary.items_new} · "
            f"<b>уведомлений:</b> {summary.notifications_sent}"
        ),
    ]
    if summary.sources_skipped:
        lines.append(f"<b>Пропущено источников:</b> {summary.sources_skipped}")

    if summary.failures:
        lines.append("<b>Ошибки:</b>")
        for failure in summary.failures[:5]:
            raw_name = " ".join(str(failure.source_name or "").split())
            name = raw_name or f"#{failure.source_id}"
            raw_error = " ".join(str(failure.error or "").split())
            error = escape_and_truncate(raw_error, 200) or _MISSING
            lines.append(f"• {escape_html(name)}: {error}")
        remaining = len(summary.failures) - 5
        if remaining > 0:
            lines.append(f"…и ещё {remaining}")

    return "\n".join(lines)


__all__ = [
    "escape_and_truncate",
    "escape_html",
    "format_collection_summary",
    "format_datetime_local",
    "format_duration",
    "format_job_card",
    "format_job_notification",
    "http_url",
    "job_status_label",
    "job_type_label",
    "match_type_label",
    "run_status_label",
    "source_type_label",
    "trigger_label",
    "truncate_text",
]
