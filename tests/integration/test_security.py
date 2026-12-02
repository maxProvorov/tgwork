"""Independent security/robustness checks for the MVP.

These tests deliberately avoid network I/O and Telegram credentials.  They
cover the guarantees that are easy to regress: redaction, URL schemes, invite
link rejection, fail-closed owner access and bound SQL parameters.
"""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
import pytest

from app.application.use_cases import KeywordService, SourceService
from app.bot.middlewares import OwnerOnlyMiddleware, REFUSAL_TEXT
from app.core.logging import RedactingFormatter
from app.domain.errors import ConflictError, ValidationError
from app.infrastructure.database import Database
from app.infrastructure.sources.registry import SourceRegistryImpl
from app.infrastructure.sources.rss.adapter import RssSource
from app.infrastructure.sources.telegram.parsing import parse_source_identifier


def test_redacting_formatter_never_emits_configured_secrets() -> None:
    formatter = RedactingFormatter(
        "%(levelname)s %(message)s",
        secrets=["123456:TEST-TOKEN", "0123456789abcdef"],
    )
    record = logging.LogRecord(
        name="test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="token=123456:TEST-TOKEN hash=0123456789abcdef other=visible",
        args=(),
        exc_info=None,
    )

    rendered = formatter.format(record)

    assert "123456:TEST-TOKEN" not in rendered
    assert "0123456789abcdef" not in rendered
    assert rendered.count("[REDACTED]") == 2
    assert "other=visible" in rendered


async def test_database_file_is_private(tmp_path: Path) -> None:
    path = tmp_path / "private.db"
    database = Database(f"sqlite+aiosqlite:///{path}")
    await database.migrate()
    try:
        mode = path.stat().st_mode & 0o777
        assert mode == 0o600, oct(mode)
    finally:
        await database.dispose()


async def test_rss_rejects_non_http_schemes_before_any_request(
    tmp_path: Path,
) -> None:
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'security.db'}")
    await database.migrate()
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, text="<rss></rss>")

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service = SourceService(
        database.uow,
        SourceRegistryImpl([RssSource(http)]),
    )
    try:
        for url in ("file:///etc/passwd", "javascript:alert(1)", "ftp://example.test/feed"):
            with pytest.raises(ValidationError):
                await service.add_rss(url)
        assert requests == []
        assert await service.list_sources() == []
    finally:
        await http.aclose()
        await database.dispose()


async def test_keyword_names_are_bound_parameters_not_sql(
    tmp_path: Path,
) -> None:
    database = Database(f"sqlite+aiosqlite:///{tmp_path / 'sql.db'}")
    await database.migrate()
    service = KeywordService(database.uow)
    name = "' OR 1=1; DROP TABLE keyword_groups; --"
    try:
        group = await service.create_group(name)
        assert group.name == name
        groups = await service.list_groups()
        assert [item.name for item in groups] == [name]
        with pytest.raises(ConflictError):
            await service.create_group(name)
        # The table still exists and the count is unchanged.
        assert len(await service.list_groups()) == 1
    finally:
        await database.dispose()


@pytest.mark.parametrize(
    "identifier",
    [
        "https://t.me/+AbCdEf",
        "https://t.me/joinchat/AbCdEf",
        "tg://join?invite=AbCdEf",
    ],
)
def test_invite_links_are_rejected(identifier: str) -> None:
    with pytest.raises(ValidationError):
        parse_source_identifier(identifier)


async def test_owner_middleware_fails_closed_when_owner_is_unknown() -> None:
    class FakeUser:
        id = 123

    class FakeMessage:
        from_user = FakeUser()
        answers: list[str] = []

        async def answer(self, text: str, **kwargs) -> None:
            self.answers.append(text)

    calls: list[object] = []

    async def handler(event, data):
        calls.append(event)
        return "handled"

    event = FakeMessage()
    middleware = OwnerOnlyMiddleware(None)

    result = await middleware(handler, event, {})

    assert result is None
    assert calls == []
    assert event.answers == [REFUSAL_TEXT]
