"""Unit tests for pure Telegram parsing helpers."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.domain.errors import ValidationError
from app.infrastructure.sources.telegram.parsing import (
    build_message_url,
    channel_raw_id,
    classify_entity,
    dialog_identifier,
    dialog_title,
    extract_message_text,
    is_readable_message,
    normalize_source_identifier,
    parse_source_identifier,
)
from tests.unit.telegram_fakes import make_channel, make_chat, make_dialog, make_message, make_user


@pytest.mark.parametrize(
    ("raw", "canonical", "username", "entity_id"),
    [
        ("@jobs_channel", "@jobs_channel", "jobs_channel", None),
        ("jobs_channel", "@jobs_channel", "jobs_channel", None),
        ("  @jobs_channel  ", "@jobs_channel", "jobs_channel", None),
        ("t.me/jobs_channel", "@jobs_channel", "jobs_channel", None),
        ("https://t.me/jobs_channel", "@jobs_channel", "jobs_channel", None),
        ("https://t.me/jobs_channel/", "@jobs_channel", "jobs_channel", None),
        ("http://www.t.me/jobs_channel", "@jobs_channel", "jobs_channel", None),
        ("https://t.me/s/jobs_channel", "@jobs_channel", "jobs_channel", None),
        ("https://t.me/s/jobs_channel/", "@jobs_channel", "jobs_channel", None),
        ("https://telegram.me/jobs_channel", "@jobs_channel", "jobs_channel", None),
        ("@Jobs_Channel", "@jobs_channel", "jobs_channel", None),
        ("123456789", "123456789", None, 123456789),
        (" 123456789 ", "123456789", None, 123456789),
        ("-1001234567890", "-1001234567890", None, -1001234567890),
        ("-1001234567890", "-1001234567890", None, -1001234567890),
    ],
)
def test_parse_source_identifier_accepts_supported_forms(
    raw: str, canonical: str, username: str | None, entity_id: int | None
) -> None:
    parsed = parse_source_identifier(raw)

    assert parsed.canonical == canonical
    assert parsed.username == username
    assert parsed.entity_id == entity_id
    assert normalize_source_identifier(raw) == canonical


@pytest.mark.parametrize(
    "raw",
    [
        "https://t.me/+AbCdEf",
        "t.me/+AbCdEf",
        "http://t.me/joinchat/AbCdEf",
        "https://t.me/joinchat/AbCdEf/",
        "tg://join?invite=AbCdEf",
    ],
)
def test_invite_links_are_rejected_with_actionable_message(raw: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        parse_source_identifier(raw)

    message = str(excinfo.value)
    assert "приглаш" in message.casefold()
    assert "список диалогов" in message.casefold()


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        None,
        "@",
        "t.me/",
        "https://example.com/jobs",
        "https://t.me/jobs/123",
        "https://t.me/c/1234567890/42",
        "not a username",
        "user-name",
        "user name",
        "+79990000000",
        "0",
        "-0",
        "@joinchat",
        "a" * 33,
    ],
)
def test_invalid_identifiers_are_rejected(raw: str | None) -> None:
    with pytest.raises(ValidationError) as excinfo:
        parse_source_identifier(raw)

    assert "Укажите" in str(excinfo.value) or "распознать" in str(excinfo.value)


def test_channel_raw_id_strips_marked_prefix() -> None:
    assert channel_raw_id(1234567890) == 1234567890
    assert channel_raw_id(-1001234567890) == 1234567890
    assert channel_raw_id("-1001234567890") == 1234567890
    assert channel_raw_id(0) is None
    assert channel_raw_id("not-a-number") is None


def test_build_message_url_public_channel() -> None:
    assert (
        build_message_url("jobs_channel", 123, 42, "channel")
        == "https://t.me/jobs_channel/42"
    )
    assert (
        build_message_url("@jobs_channel", 123, 42, "supergroup")
        == "https://t.me/jobs_channel/42"
    )


def test_build_message_url_private_channel_and_supergroup() -> None:
    assert (
        build_message_url(None, 1234567890, 42, "channel")
        == "https://t.me/c/1234567890/42"
    )
    assert (
        build_message_url(None, -1001234567890, 42, "supergroup")
        == "https://t.me/c/1234567890/42"
    )


@pytest.mark.parametrize(
    ("username", "entity_id", "message_id", "dialog_type"),
    [
        ("jobs_channel", 123, 42, "group"),
        ("jobs_channel", 123, 42, "user"),
        (None, 123, 42, "group"),
        (None, 123, 42, "user"),
        (None, 1234567890, 42, "unknown"),
        (None, None, 42, "channel"),
        (None, 1234567890, None, "channel"),
        (None, 1234567890, 0, "channel"),
        (None, 1234567890, -1, "channel"),
        (None, 1234567890, "bad", "channel"),
    ],
)
def test_build_message_url_returns_none_without_public_link(
    username: str | None,
    entity_id: int | None,
    message_id: int | None,
    dialog_type: str,
) -> None:
    assert build_message_url(username, entity_id, message_id, dialog_type) is None


def test_extract_message_text_supports_text_caption_and_raw_message() -> None:
    assert extract_message_text(make_message(1, "  Vacancy text  ")) == "Vacancy text"

    caption_only = SimpleNamespace(id=2, text=None, message=None, caption="Caption job")
    assert extract_message_text(caption_only) == "Caption job"

    raw_only = SimpleNamespace(id=3, text=None, message="Raw text", caption=None)
    assert extract_message_text(raw_only) == "Raw text"

    assert extract_message_text(SimpleNamespace(id=4, text="   ", caption="")) == ""
    assert extract_message_text(SimpleNamespace(id=5, text="Service", action=object())) == ""
    assert extract_message_text(None) == ""


def test_is_readable_message_skips_service_outgoing_and_empty() -> None:
    assert is_readable_message(make_message(1, "Normal vacancy")) is True

    assert is_readable_message(make_message(2, "Service", action=object())) is False
    assert is_readable_message(make_message(3, "My own post", out=True)) is False
    assert is_readable_message(make_message(4, "")) is False
    assert is_readable_message(make_message(5, "   ")) is False
    assert is_readable_message(SimpleNamespace(id=None, text="No ID")) is False
    assert is_readable_message(None) is False


def test_dialog_identifier_prefers_username_then_numeric_id() -> None:
    public = make_dialog(make_channel(101, "Jobs", username="jobs_channel"))
    private = make_dialog(make_channel(102, "Private"))
    group = make_dialog(make_chat(103, "Friends"))

    assert dialog_identifier(public) == "@jobs_channel"
    assert dialog_identifier(private) == "102"
    assert dialog_identifier(group) == "103"
    assert dialog_identifier(public.entity) == "@jobs_channel"


def test_dialog_type_classification() -> None:
    assert classify_entity(make_channel(1, "Broadcast")) == "channel"
    assert classify_entity(make_channel(2, "Super", megagroup=True)) == "supergroup"
    assert classify_entity(make_chat(3, "Basic group")) == "group"
    assert classify_entity(make_user(4, "Durov", username="durov")) == "user"
    assert classify_entity(SimpleNamespace(id=5, megagroup=True)) == "supergroup"
    assert classify_entity(SimpleNamespace(id=6, title="Plain")) == "group"
    assert classify_entity(None) == "unknown"


def test_dialog_title_falls_back_to_entity_title_and_user_name() -> None:
    channel = make_channel(1, "Channel title")
    assert dialog_title(SimpleNamespace(entity=channel, title="Dialog title")) == "Dialog title"
    assert dialog_title(SimpleNamespace(entity=channel)) == "Channel title"
    assert dialog_title(SimpleNamespace(entity=make_user(2, "Pavel"))) == "Pavel"
    assert dialog_title(SimpleNamespace(entity=SimpleNamespace(id=3))) == "Без названия"
