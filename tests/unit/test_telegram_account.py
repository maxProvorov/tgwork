"""Unit tests for the Telegram account service (fake Telethon client only)."""

from __future__ import annotations

import stat

import pytest
from telethon.tl.types import PeerChannel, PeerChat

from app.core.config import Settings
from app.domain.entities import Source, SourceType
from app.domain.errors import SourceAuthError, SourceUnavailableError, ValidationError
from app.domain.interfaces.source import DialogInfo
from app.infrastructure.sources.telegram.account import TelegramAccount
from tests.unit.telegram_fakes import (
    FakeClient,
    entity_map,
    make_channel,
    make_chat,
    make_dialog,
    make_settings,
    make_user,
)


def _source(identifier: str, config: dict | None = None) -> Source:
    return Source(
        name="Test source",
        source_type=SourceType.TELEGRAM,
        identifier=identifier,
        config=config or {},
    )


async def test_account_construction_is_lazy_without_credentials(tmp_path) -> None:
    settings = Settings(
        _env_file=None,
        telegram_api_id=None,
        telegram_api_hash=None,
        telegram_session_name=str(tmp_path / "telegram"),
    )
    account = TelegramAccount(settings)

    assert account.client is None
    with pytest.raises(SourceUnavailableError, match="TELEGRAM_API_ID"):
        await account.connect()
    assert account.client is None


async def test_connect_is_idempotent_and_disconnect_is_safe(tmp_path) -> None:
    fake = FakeClient()
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    first = await account.connect()
    second = await account.connect()

    assert first is fake
    assert second is fake
    assert fake.connect_count == 1

    await account.disconnect()
    await account.disconnect()
    assert fake.disconnect_count == 1

    await account.connect()
    assert fake.connect_count == 2


async def test_connect_creates_session_with_owner_only_permissions(tmp_path) -> None:
    session_file = tmp_path / "telegram.session"
    session_file.write_text("", encoding="utf-8")
    session_file.chmod(0o644)

    fake = FakeClient()
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )
    await account.connect()

    mode = stat.S_IMODE(session_file.stat().st_mode)
    assert mode == 0o600


async def test_connect_translates_connection_errors(tmp_path) -> None:
    fake = FakeClient()
    fake.connect_error = OSError("network is down")
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    with pytest.raises(SourceUnavailableError, match="подключиться"):
        await account.connect()


async def test_authorization_status_and_require_authorized(tmp_path) -> None:
    fake = FakeClient(authorized=False)
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    assert await account.is_authorized() is False
    with pytest.raises(SourceAuthError, match="login_telegram"):
        await account.ensure_authorized()


async def test_get_me_returns_telethon_user(tmp_path) -> None:
    me = make_user(777, "Pavel", username="durov")
    fake = FakeClient(me=me)
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    result = await account.get_me()

    assert result is me
    assert result.id == 777
    assert result.username == "durov"


async def test_get_me_requires_authorization(tmp_path) -> None:
    fake = FakeClient(authorized=False)
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    with pytest.raises(SourceAuthError):
        await account.get_me()


async def test_list_dialogs_filters_users_bots_and_left_chats(tmp_path) -> None:
    jobs = make_channel(101, "Python Jobs", username="python_jobs")
    news = make_channel(102, "Новости")
    group = make_chat(103, "Job Chat")
    supergroup = make_channel(104, "Vacancies", megagroup=True, username="vacancies")
    user = make_user(105, "Pavel", username="durov")
    bot = make_user(106, "JobBot", username="job_bot", bot=True)
    left = make_channel(107, "Left chat", left=True)

    fake = FakeClient(
        dialogs=[
            make_dialog(jobs),
            make_dialog(news),
            make_dialog(group),
            make_dialog(supergroup),
            make_dialog(user),
            make_dialog(bot),
            make_dialog(left),
        ]
    )
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    dialogs = await account.list_dialogs()

    assert [dialog.identifier for dialog in dialogs] == [
        "@python_jobs",
        "102",
        "103",
        "@vacancies",
    ]
    assert [dialog.dialog_type for dialog in dialogs] == [
        "channel",
        "channel",
        "group",
        "supergroup",
    ]
    assert all(dialog.is_member for dialog in dialogs)
    assert fake.get_dialogs_calls == [{"limit": 200}]


async def test_list_dialogs_filters_query_case_insensitively(tmp_path) -> None:
    jobs = make_channel(101, "Python Jobs", username="python_jobs")
    other = make_channel(102, "Java Jobs", username="java_jobs")
    fake = FakeClient(
        dialogs=[make_dialog(jobs), make_dialog(other)]
    )
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    by_title = await account.list_dialogs(query="PYTHON")
    by_username = await account.list_dialogs(query="JAVA_JOBS")
    no_match = await account.list_dialogs(query="golang")

    assert [dialog.identifier for dialog in by_title] == ["@python_jobs"]
    assert [dialog.identifier for dialog in by_username] == ["@java_jobs"]
    assert no_match == []
    assert all(call["limit"] == 200 for call in fake.get_dialogs_calls)


async def test_list_dialogs_limit_and_zero_limit(tmp_path) -> None:
    fake = FakeClient(
        dialogs=[
            make_dialog(make_channel(1, "One")),
            make_dialog(make_channel(2, "Two")),
        ]
    )
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    assert [dialog.entity_id for dialog in await account.list_dialogs(limit=1)] == [1]
    assert await account.list_dialogs(limit=0) == []
    assert fake.get_dialogs_calls == [{"limit": 1}]


async def test_resolve_dialog_by_username_and_link(tmp_path) -> None:
    channel = make_channel(201, "Jobs", username="jobs")
    fake = FakeClient(entities=entity_map(channel))
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    by_link = await account.resolve_dialog("https://t.me/s/jobs")
    by_username = await account.resolve_dialog("@jobs")

    assert by_link == by_username
    assert by_link.identifier == "@jobs"
    assert by_link.entity_id == 201
    assert by_link.title == "Jobs"
    assert by_link.dialog_type == "channel"
    assert by_link.is_member is True
    assert fake.get_entity_calls[0] == "@jobs"


async def test_resolve_dialog_numeric_falls_back_to_peer_channel(tmp_path) -> None:
    channel = make_channel(1234567890, "Private jobs")
    fake = FakeClient(entities=entity_map(channel))
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    info = await account.resolve_dialog("-1001234567890")

    assert info.identifier == "1234567890"
    assert info.entity_id == 1234567890
    assert info.dialog_type == "channel"
    assert fake.get_entity_calls[0] == -1001234567890
    peer = fake.get_entity_calls[1]
    assert isinstance(peer, PeerChannel)
    assert peer.channel_id == 1234567890


async def test_resolve_dialog_numeric_basic_group_uses_peer_chat(tmp_path) -> None:
    group = make_chat(555, "Friends")
    fake = FakeClient(entities=entity_map(group))
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    info = await account.resolve_dialog("-555")

    assert info.identifier == "555"
    assert info.dialog_type == "group"
    assert isinstance(fake.get_entity_calls[1], PeerChat)


async def test_resolve_positive_numeric_falls_back_to_peer_chat(tmp_path) -> None:
    group = make_chat(555, "Friends")
    fake = FakeClient(entities={("chat", 555): group})
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    info = await account.resolve_dialog("555")

    assert info.identifier == "555"
    assert info.dialog_type == "group"
    assert fake.get_entity_calls[0] == 555
    assert isinstance(fake.get_entity_calls[1], PeerChannel)
    assert isinstance(fake.get_entity_calls[2], PeerChat)


async def test_resolve_dialog_rejects_invite_links_before_network(tmp_path) -> None:
    fake = FakeClient()
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    with pytest.raises(ValidationError, match="приглаш"):
        await account.resolve_dialog("https://t.me/+AbCdEf")

    assert fake.connect_count == 0


async def test_resolve_dialog_unknown_chat_is_actionable(tmp_path) -> None:
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: FakeClient()
    )

    with pytest.raises(SourceUnavailableError, match="не найден"):
        await account.resolve_dialog("@missing_chat")


async def test_resolve_dialog_rejects_users(tmp_path) -> None:
    user = make_user(42, "Pavel", username="durov")
    account = TelegramAccount(
        make_settings(tmp_path),
        client_factory=lambda: FakeClient(entities=entity_map(user)),
    )

    with pytest.raises(ValidationError, match="Личные чаты"):
        await account.resolve_dialog("@durov")


async def test_resolve_dialog_requires_authorization(tmp_path) -> None:
    account = TelegramAccount(
        make_settings(tmp_path),
        client_factory=lambda: FakeClient(authorized=False),
    )

    with pytest.raises(SourceAuthError, match="login_telegram"):
        await account.resolve_dialog("@jobs")


async def test_get_entity_for_prefers_configured_entity_id(tmp_path) -> None:
    jobs = make_channel(301, "Jobs", username="jobs")
    other = make_channel(302, "Other", username="other")
    fake = FakeClient(entities=entity_map(jobs, other))
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )
    source = _source(
        "@other",
        {"entity_id": 301, "username": "other", "dialog_type": "channel"},
    )

    entity = await account.get_entity_for(source)

    assert entity is jobs
    assert fake.get_entity_calls[0] == 301


async def test_get_entity_for_falls_back_to_username(tmp_path) -> None:
    jobs = make_channel(301, "Jobs", username="jobs")
    fake = FakeClient(entities=entity_map(jobs))
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )
    source = _source("@jobs", {"entity_id": 999})

    entity = await account.get_entity_for(source)

    assert entity is jobs
    assert fake.get_entity_calls[0] == 999
    assert isinstance(fake.get_entity_calls[1], PeerChannel)
    assert isinstance(fake.get_entity_calls[2], PeerChat)
    assert fake.get_entity_calls[3] == "@jobs"


async def test_get_entity_for_numeric_identifier(tmp_path) -> None:
    channel = make_channel(1234567890, "Private")
    fake = FakeClient(entities=entity_map(channel))
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )

    entity = await account.get_entity_for(_source("-1001234567890"))

    assert entity is channel
    assert isinstance(fake.get_entity_calls[1], PeerChannel)


async def test_get_entity_for_unresolvable_source(tmp_path) -> None:
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: FakeClient()
    )
    source = _source("@missing", {"entity_id": 999})

    with pytest.raises(SourceUnavailableError) as excinfo:
        await account.get_entity_for(source)

    message = str(excinfo.value)
    assert "Test source" in message or "missing" in message
    assert "список диалогов" in message


async def test_get_entity_for_rejects_invite_identifier(tmp_path) -> None:
    fake = FakeClient()
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )
    source = _source("https://t.me/+AbCdEf")

    with pytest.raises(ValidationError, match="приглаш"):
        await account.get_entity_for(source)

    assert fake.connect_count == 0
    assert fake.get_entity_calls == []


async def test_build_source_identity_returns_identifier_config_name(tmp_path) -> None:
    channel = make_channel(201, "Jobs", username="jobs")
    fake = FakeClient(entities=entity_map(channel))
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: fake
    )
    info = await account.resolve_dialog("@jobs")

    identifier, config, name = account.build_source_identity(info)

    assert identifier == "@jobs"
    assert name == "Jobs"
    assert config == {
        "entity_id": 201,
        "dialog_type": "channel",
        "username": "jobs",
    }


async def test_build_source_identity_accepts_dialog_objects(tmp_path) -> None:
    channel = make_channel(202, "Private")
    account = TelegramAccount(
        make_settings(tmp_path), client_factory=lambda: FakeClient()
    )

    identity = account.build_source_identity(make_dialog(channel))

    assert isinstance(identity, tuple)
    assert identity.identifier == "202"
    assert identity.name == "Private"
    assert identity.config == {
        "entity_id": 202,
        "dialog_type": "channel",
        "username": None,
    }


def test_build_source_identity_returns_dialog_info_compatible_values() -> None:
    info = DialogInfo(
        identifier="@jobs",
        title="Jobs",
        dialog_type="supergroup",
        entity_id=55,
        username="jobs",
    )
    account = TelegramAccount.__new__(TelegramAccount)  # no client needed

    identity = account.build_source_identity(info)

    assert identity.identifier == "@jobs"
    assert identity.config == {
        "entity_id": 55,
        "dialog_type": "supergroup",
        "username": "jobs",
    }
