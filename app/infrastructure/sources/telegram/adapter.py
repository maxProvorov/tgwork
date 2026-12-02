"""Telethon implementation of the ``JobSource`` port."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, TypeVar

from telethon.errors import FloodWaitError

from app.domain.entities import Source, SourceType, ensure_utc
from app.domain.errors import (
    SourceAuthError,
    SourceError,
    SourceRateLimitError,
    SourceUnavailableError,
    ValidationError,
)
from app.domain.interfaces.source import FetchResult, RawJob
from app.domain.services.text import make_title
from app.domain.services.scan import ScanWindow, scan_window_from_config
from app.infrastructure.sources.telegram.account import TelegramAccount
from app.infrastructure.sources.telegram.parsing import (
    build_message_url,
    classify_entity,
    entity_username,
    extract_message_text,
    is_readable_message,
    parse_source_identifier,
)

T = TypeVar("T")

logger = logging.getLogger(__name__)

_MAX_LIMIT = 200

_AUTHORIZATION_MESSAGE = (
    "Сессия Telegram не авторизована. Выполните "
    "`python scripts/login_telegram.py` и повторите попытку."
)


def _clamp_limit(value: Any, default: int = 50) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(1, min(number, _MAX_LIMIT))


def _rate_limit_error(seconds: int) -> SourceRateLimitError:
    error = SourceRateLimitError(
        "Telegram ограничил частоту запросов: нужно подождать "
        f"{seconds} сек. Сбор по этому источнику остановлен, курсор не изменён."
    )
    error.seconds = seconds  # type: ignore[attr-defined]
    error.retry_after_seconds = seconds  # type: ignore[attr-defined]
    return error


class TelegramJobSource:
    """Reads messages from one Telegram channel/group through a user account."""

    source_type = SourceType.TELEGRAM
    display_name = "Telegram"

    def __init__(
        self,
        account: TelegramAccount,
        initial_limit: int | None = None,
        flood_sleep_threshold: int | None = None,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        self._account = account

        account_settings = getattr(account, "settings", None)
        if initial_limit is None:
            initial_limit = getattr(account_settings, "telegram_initial_limit", 30)
        if flood_sleep_threshold is None:
            flood_sleep_threshold = getattr(
                account_settings, "telegram_flood_sleep_threshold", 60
            )

        self._initial_limit = _clamp_limit(initial_limit)
        try:
            threshold = int(flood_sleep_threshold)
        except (TypeError, ValueError):
            threshold = 60
        self._flood_sleep_threshold = max(0, threshold)
        self._logger = logger or logging.getLogger(__name__)

    @property
    def account(self) -> TelegramAccount:
        return self._account

    @property
    def initial_limit(self) -> int:
        return self._initial_limit

    @property
    def flood_sleep_threshold(self) -> int:
        return self._flood_sleep_threshold

    # ------------------------------------------------------------------
    # JobSource protocol
    # ------------------------------------------------------------------
    async def fetch(self, source: Source, *, limit: int = 50) -> FetchResult:
        effective_limit = _clamp_limit(limit)
        warnings: list[str] = []
        cursor = self._parse_cursor(source.last_processed_id, source, warnings)
        window = scan_window_from_config(source.config)

        async def operation() -> tuple[Any, list[Any]]:
            client = await self._ensure_authorized()
            entity = await self._account.get_entity_for(source)
            messages = await self._load_messages(
                client,
                entity,
                cursor=cursor,
                limit=effective_limit,
                since=window.since,
                until=window.until,
            )
            return entity, messages

        try:
            entity, messages = await self._with_flood_retry(
                operation, source=source
            )
        except SourceError:
            raise
        except FloodWaitError as exc:  # defensive; normally handled above
            raise _rate_limit_error(self._flood_seconds(exc)) from exc
        except Exception as exc:
            self._logger.exception(
                "Не удалось прочитать сообщения Telegram-источника %s (id=%s).",
                source.name,
                source.id,
            )
            raise SourceUnavailableError(
                f"Не удалось прочитать сообщения Telegram-источника "
                f"«{source.name}». Проверьте доступ к чату и повторите позже."
            ) from exc

        items, next_cursor = self._map_messages(
            source, entity, messages, window=window
        )
        if warnings:
            self._logger.info(
                "Telegram-источник %s (id=%s): %s",
                source.name,
                source.id,
                "; ".join(warnings),
            )
        return FetchResult(items=items, next_cursor=next_cursor, warnings=warnings)

    async def validate(self, source: Source) -> None:
        try:
            await self._ensure_authorized(require_client=False)
            await self._account.get_entity_for(source)
        except SourceError:
            raise
        except FloodWaitError as exc:
            raise _rate_limit_error(self._flood_seconds(exc)) from exc
        except Exception as exc:
            self._logger.warning(
                "Не удалось проверить Telegram-источник %s (id=%s): %s",
                source.name,
                source.id,
                type(exc).__name__,
            )
            raise SourceUnavailableError(
                f"Не удалось проверить Telegram-источник «{source.name}». "
                "Убедитесь, что аккаунт авторизован и состоит в чате."
            ) from exc

    # ------------------------------------------------------------------
    # Message reading
    # ------------------------------------------------------------------
    async def _ensure_authorized(self, *, require_client: bool = True) -> Any:
        """Use ``TelegramAccount.ensure_authorized`` or a simpler fake.

        Test doubles may implement only ``connect()``/``is_authorized()``;
        production accounts expose the one-call helper.
        """

        ensure = getattr(self._account, "ensure_authorized", None)
        if callable(ensure):
            client = ensure()
            if inspect.isawaitable(client):
                client = await client
        else:
            client = None
            connect = getattr(self._account, "connect", None)
            if callable(connect):
                connected = connect()
                if inspect.isawaitable(connected):
                    connected = await connected
                if connected is not None:
                    client = connected
            checker = getattr(self._account, "is_authorized", None)
            if callable(checker):
                authorized = checker()
                if inspect.isawaitable(authorized):
                    authorized = await authorized
                if not authorized:
                    raise SourceAuthError(_AUTHORIZATION_MESSAGE)
            if client is None:
                client = getattr(self._account, "client", None)

        if client is None:
            client = getattr(self._account, "client", None)
        if client is None and require_client:
            raise SourceUnavailableError(
                "Telegram-клиент недоступен. Проверьте настройки аккаунта и "
                "повторите попытку."
            )
        return client

    async def _load_messages(
        self,
        client: Any,
        entity: Any,
        *,
        cursor: int | None,
        limit: int,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[Any]:
        if cursor is None:
            if since is not None:
                # Historical scan: start at the requested date and move
                # forward.  The date window is applied again in _map_messages
                # (offset_date is inclusive and backend-dependent).
                iterator = client.iter_messages(
                    entity,
                    offset_date=since,
                    reverse=True,
                    limit=limit,
                )
                return await self._consume_iterator(iterator)

            if until is not None:
                # Only an upper bound: take the newest messages before it.
                result = await client.get_messages(
                    entity,
                    limit=self._initial_limit,
                    offset_date=until,
                )
                messages = self._as_list(result)
                messages.reverse()
                return messages

            # First run without a window: only the most recent messages.
            result = await client.get_messages(entity, limit=self._initial_limit)
            messages = self._as_list(result)
            messages.reverse()
            return messages

        iterator = client.iter_messages(
            entity,
            min_id=cursor,
            reverse=True,
            limit=limit,
        )
        return await self._consume_iterator(iterator)

    async def _consume_iterator(self, iterator: Any) -> list[Any]:
        if inspect.isawaitable(iterator):
            # Tolerate test doubles implemented as ``async def`` returning an
            # async iterator; real Telethon returns the iterator directly.
            iterator = await iterator
        collected: list[Any] = []
        if hasattr(iterator, "__aiter__"):
            async for message in iterator:
                if message is not None:
                    collected.append(message)
        else:  # pragma: no cover - defensive support for simple list doubles
            for message in iterator:
                if message is not None:
                    collected.append(message)
        return collected

    @staticmethod
    def _as_list(result: Any) -> list[Any]:
        if result is None:
            return []
        if isinstance(result, (list, tuple)):
            return [message for message in result if message is not None]
        try:
            return [message for message in result if message is not None]
        except TypeError:
            return [result]

    def _map_messages(
        self,
        source: Source,
        entity: Any,
        messages: list[Any],
        *,
        window: ScanWindow | None = None,
    ) -> tuple[list[RawJob], str | None]:
        config = source.config or {}
        entity_id = config.get("entity_id")
        if entity_id is None:
            entity_id = getattr(entity, "id", None)

        dialog_type = str(
            config.get("dialog_type") or classify_entity(entity) or "unknown"
        )
        username = self._message_username(source, entity, config)

        items: list[RawJob] = []
        max_message_id: int | None = None

        for message in messages:
            message_id = getattr(message, "id", None)
            if isinstance(message_id, int) and message_id > 0:
                if max_message_id is None or message_id > max_message_id:
                    max_message_id = message_id

            if not is_readable_message(message):
                continue
            text = extract_message_text(message)
            if not text or message_id is None:
                continue

            published_at = ensure_utc(getattr(message, "date", None))
            if window is not None and not window.contains(published_at):
                continue

            items.append(
                RawJob(
                    title=make_title(text),
                    description=text,
                    external_id=str(message_id),
                    url=build_message_url(
                        username,
                        entity_id,
                        message_id,
                        dialog_type,
                    ),
                    published_at=published_at,
                )
            )

        next_cursor = str(max_message_id) if max_message_id is not None else None
        self._logger.debug(
            "Telegram-источник %s (id=%s): сообщений=%s, пригодных=%s, "
            "следующий курсор=%s.",
            source.name,
            source.id,
            len(messages),
            len(items),
            next_cursor,
        )
        return items, next_cursor

    @staticmethod
    def _message_username(
        source: Source, entity: Any, config: dict[str, Any]
    ) -> str | None:
        raw = config.get("username") or entity_username(entity)
        if raw:
            cleaned = str(raw).strip().lstrip("@")
            if cleaned:
                return cleaned
        try:
            parsed = parse_source_identifier(source.identifier)
        except ValidationError:
            return None
        return parsed.username

    # ------------------------------------------------------------------
    # Cursor and flood handling
    # ------------------------------------------------------------------
    def _parse_cursor(
        self, raw_cursor: str | None, source: Source, warnings: list[str]
    ) -> int | None:
        if raw_cursor is None or str(raw_cursor).strip() == "":
            return None
        try:
            cursor = int(str(raw_cursor).strip())
        except (TypeError, ValueError):
            cursor = 0
        if cursor <= 0:
            warning = (
                "Некорректный курсор Telegram — выполняю первый сбор "
                "по последним сообщениям."
            )
            self._logger.warning(
                "Telegram-источник %s (id=%s): %s (курсор=%r).",
                source.name,
                source.id,
                warning,
                raw_cursor,
            )
            warnings.append(warning)
            return None
        return cursor

    async def _with_flood_retry(
        self,
        operation: Callable[[], Awaitable[T]],
        *,
        source: Source,
    ) -> T:
        try:
            return await operation()
        except FloodWaitError as exc:
            seconds = self._flood_seconds(exc)
            if seconds > self._flood_sleep_threshold:
                raise _rate_limit_error(seconds) from exc

            self._logger.warning(
                "Telegram просит подождать %s с (источник %s, id=%s); "
                "жду и повторяю один раз.",
                seconds,
                source.name,
                source.id,
            )
            await asyncio.sleep(seconds)
            try:
                return await operation()
            except FloodWaitError as retry_exc:
                raise _rate_limit_error(self._flood_seconds(retry_exc)) from retry_exc

    @staticmethod
    def _flood_seconds(exc: FloodWaitError) -> int:
        try:
            return max(0, int(getattr(exc, "seconds", 0) or 0))
        except (TypeError, ValueError):  # pragma: no cover - defensive
            return 0


__all__ = ["TelegramJobSource"]
