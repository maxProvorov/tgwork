"""Source management use cases."""

from __future__ import annotations

import logging
from typing import Any, Callable
from urllib.parse import urlsplit

from app.application.dto import SourceStatus, TelegramAuthStatus
from app.domain.entities import JobType, Source, SourceType, utcnow
from app.domain.errors import (
    ConflictError,
    DomainError,
    NotFoundError,
    SourceUnavailableError,
    ValidationError,
)
from app.domain.interfaces import (
    DialogInfo,
    DialogProvider,
    SourceRegistry,
    UnitOfWork,
)
from app.domain.services.scan import (
    SCAN_SINCE_KEY,
    SCAN_UNTIL_KEY,
    format_scan_bound,
    parse_scan_bound,
)

_ERROR_LIMIT = 500
_NAME_LIMIT = 200
_IDENTIFIER_LIMIT = 500

#: Remote OK exposes one global JSON feed, so the identifier is fixed.
REMOTEOK_API_URL = "https://remoteok.com/api"


def _truncate(value: str, limit: int = _ERROR_LIMIT) -> str:
    return value[:limit]


def _error_text(exc: BaseException) -> str:
    return _truncate(str(exc).strip() or exc.__class__.__name__)


def _clean_identifier(identifier: str, *, label: str = "identifier") -> str:
    value = (identifier or "").strip()
    if not value:
        raise ValidationError(f"{label.capitalize()} must not be empty")
    if len(value) > _IDENTIFIER_LIMIT:
        raise ValidationError(
            f"{label.capitalize()} must be at most {_IDENTIFIER_LIMIT} characters"
        )
    return value


def _clean_name(value: str | None, fallback: str) -> str:
    name = (value or "").strip() or fallback.strip()
    if not name:
        raise ValidationError("Source name must not be empty")
    return name[:_NAME_LIMIT]


def _validate_feed_url(url: str) -> str:
    value = _clean_identifier(url, label="rss url")
    parts = urlsplit(value)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValidationError("RSS URL must start with http:// or https://")
    return value


def _dialog_source(
    dialog: DialogInfo,
    *,
    name: str | None,
    job_type: JobType,
) -> Source:
    identifier = (dialog.identifier or "").strip()
    if not identifier:
        raise ValidationError("Telegram dialog has no identifier")
    if len(identifier) > _IDENTIFIER_LIMIT:
        raise ValidationError(
            f"Identifier must be at most {_IDENTIFIER_LIMIT} characters"
        )
    config: dict[str, Any] = {
        "entity_id": dialog.entity_id,
        "username": dialog.username,
        "dialog_type": dialog.dialog_type,
    }
    return Source(
        name=_clean_name(name, dialog.title or identifier),
        source_type=SourceType.TELEGRAM,
        identifier=identifier,
        job_type=job_type,
        config=config,
    )


def _extract_user(me: Any) -> tuple[str | None, int | None]:
    """Read ``id`` / name fields from a dict or an arbitrary object."""
    if me is None:
        return None, None

    if isinstance(me, dict):
        raw_id = me.get("id")
        first = me.get("first_name")
        last = me.get("last_name")
        username = me.get("username")
    else:
        raw_id = getattr(me, "id", None)
        first = getattr(me, "first_name", None)
        last = getattr(me, "last_name", None)
        username = getattr(me, "username", None)

    name = " ".join(part for part in (first, last) if part).strip()
    if not name:
        name = username or ""
    user_id = int(raw_id) if raw_id is not None else None
    return (name or None), user_id


class SourceService:
    """Adds, lists, toggles and validates collection sources."""

    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        registry: SourceRegistry,
        dialog_provider: DialogProvider | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._registry = registry
        self._dialog_provider = dialog_provider
        self._logger = logging.getLogger(__name__)

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------
    async def list_sources(self, *, active_only: bool = False) -> list[Source]:
        async with self._uow_factory() as uow:
            return await uow.sources.list(active_only=active_only)

    async def get_source(self, source_id: int) -> Source:
        async with self._uow_factory() as uow:
            source = await uow.sources.get(source_id)
        if source is None:
            raise NotFoundError(f"Source {source_id} not found")
        return source

    async def source_statuses(self) -> list[SourceStatus]:
        async with self._uow_factory() as uow:
            sources = await uow.sources.list()
            statuses: list[SourceStatus] = []
            for source in sources:
                runs = await uow.runs.list_recent(limit=1, source_id=source.id)
                job_count = await uow.jobs.count(source_id=source.id)
                statuses.append(
                    SourceStatus(
                        source=source,
                        last_run=runs[0] if runs else None,
                        job_count=job_count,
                    )
                )
            return statuses

    # ------------------------------------------------------------------
    # Telegram
    # ------------------------------------------------------------------
    async def add_telegram(
        self,
        identifier: str,
        *,
        name: str | None = None,
        job_type: JobType = JobType.VACANCY,
    ) -> Source:
        identifier = _clean_identifier(identifier, label="telegram identifier")
        provider = self._require_dialog_provider()
        dialog = await self._resolve_dialog(provider, identifier)
        source = _dialog_source(dialog, name=name, job_type=job_type)
        return await self._insert(source)

    async def add_dialog(
        self,
        dialog: DialogInfo,
        *,
        job_type: JobType = JobType.VACANCY,
    ) -> Source:
        source = _dialog_source(dialog, name=None, job_type=job_type)
        return await self._insert(source)

    async def list_dialogs(
        self,
        *,
        query: str | None = None,
        limit: int = 200,
    ) -> list[DialogInfo]:
        provider = self._require_dialog_provider()
        normalized_query = (query or "").strip() or None
        try:
            return await provider.list_dialogs(limit=limit, query=normalized_query)
        except DomainError:
            raise
        except Exception as exc:  # noqa: BLE001 - translate adapter failures
            raise SourceUnavailableError(
                f"Could not load Telegram dialogs: {exc}"
            ) from exc

    async def telegram_auth_status(self) -> TelegramAuthStatus:
        provider = self._dialog_provider
        if provider is None:
            return TelegramAuthStatus(
                authorized=False,
                error="Telegram account provider is not configured",
            )

        try:
            is_authorized = getattr(provider, "is_authorized", None)
            get_me = getattr(provider, "get_me", None)
            if not callable(is_authorized) and not callable(get_me):
                return TelegramAuthStatus(
                    authorized=False,
                    error="Provider does not expose authorization status",
                )
            if callable(is_authorized) and not bool(await is_authorized()):
                return TelegramAuthStatus(authorized=False)

            user_name: str | None = None
            user_id: int | None = None
            if callable(get_me):
                user_name, user_id = _extract_user(await get_me())
            return TelegramAuthStatus(
                authorized=True,
                user_name=user_name,
                user_id=user_id,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced in the status DTO
            return TelegramAuthStatus(
                authorized=False,
                error=_error_text(exc),
            )

    # ------------------------------------------------------------------
    # Feed / API sources
    # ------------------------------------------------------------------
    async def add_rss(
        self,
        url: str,
        *,
        name: str | None = None,
        job_type: JobType = JobType.VACANCY,
    ) -> Source:
        url = _validate_feed_url(url)
        host = urlsplit(url).hostname or url
        source = Source(
            name=_clean_name(name, host),
            source_type=SourceType.RSS,
            identifier=url,
            job_type=job_type,
        )
        await self._ensure_unique(source.source_type, source.identifier)
        adapter = self._registry.get(SourceType.RSS)
        await adapter.validate(source)
        return await self._insert(source)

    async def add_remoteok(
        self,
        *,
        name: str = "Remote OK",
        job_type: JobType = JobType.VACANCY,
    ) -> Source:
        source = Source(
            name=_clean_name(name, "Remote OK"),
            source_type=SourceType.REMOTEOK,
            identifier=REMOTEOK_API_URL,
            job_type=job_type,
        )
        await self._ensure_unique(source.source_type, source.identifier)
        adapter = self._registry.get(SourceType.REMOTEOK)
        await adapter.validate(source)
        return await self._insert(source)

    # ------------------------------------------------------------------
    # Mutations
    # ------------------------------------------------------------------
    async def toggle_source(self, source_id: int) -> Source:
        async with self._uow_factory() as uow:
            source = await uow.sources.get(source_id)
            if source is None:
                raise NotFoundError(f"Source {source_id} not found")
            source.is_active = not source.is_active
            source.updated_at = utcnow()
            updated = await uow.sources.update(source)
            await uow.commit()
            return updated

    async def delete_source(self, source_id: int) -> None:
        async with self._uow_factory() as uow:
            source = await uow.sources.get(source_id)
            if source is None:
                raise NotFoundError(f"Source {source_id} not found")
            await uow.sources.delete(source_id)
            await uow.commit()

    async def set_job_type(self, source_id: int, job_type: JobType) -> Source:
        """Change how offers from this source are labelled in notifications."""

        if not isinstance(job_type, JobType):
            try:
                job_type = JobType(str(job_type))
            except ValueError as exc:
                raise ValidationError(f"Unknown job type {job_type!r}") from exc

        async with self._uow_factory() as uow:
            source = await uow.sources.get(source_id)
            if source is None:
                raise NotFoundError(f"Source {source_id} not found")
            source.job_type = job_type
            source.updated_at = utcnow()
            updated = await uow.sources.update(source)
            await uow.commit()
            return updated

    async def set_scan_range(
        self,
        source_id: int,
        *,
        since: object | None,
        until: object | None,
    ) -> Source:
        """Set optional date bounds and reset the source cursor.

        The next collection re-reads the selected period from the beginning
        (up to the configured per-source limit), while existing jobs stay in
        the database and keep deduplication active.  Passing ``None`` for both
        bounds clears the window and returns to the normal "latest N / cursor"
        behaviour.
        """

        since_dt = parse_scan_bound(since)
        until_dt = parse_scan_bound(until)
        if since is not None and since_dt is None:
            raise ValidationError("Scan start date is invalid")
        if until is not None and until_dt is None:
            raise ValidationError("Scan end date is invalid")
        if since_dt is not None and until_dt is not None and since_dt > until_dt:
            raise ValidationError("Scan start date must be before the end date")

        async with self._uow_factory() as uow:
            source = await uow.sources.get(source_id)
            if source is None:
                raise NotFoundError(f"Source {source_id} not found")

            config = dict(source.config or {})
            if since_dt is None:
                config.pop(SCAN_SINCE_KEY, None)
            else:
                config[SCAN_SINCE_KEY] = format_scan_bound(since_dt)
            if until_dt is None:
                config.pop(SCAN_UNTIL_KEY, None)
            else:
                config[SCAN_UNTIL_KEY] = format_scan_bound(until_dt)

            source.config = config
            source.last_processed_id = None
            source.last_checked_at = None
            source.last_error = None
            source.error_count = 0
            source.updated_at = utcnow()
            updated = await uow.sources.update(source)
            await uow.commit()
            return updated

    async def reset_context(
        self, source_id: int, *, delete_jobs: bool = False
    ) -> Source:
        """Forget the reading position and optionally delete stored jobs.

        ``delete_jobs=True`` is the "clean context" action: the next scan can
        find and notify the same messages again.  The scan date window is kept.
        """

        async with self._uow_factory() as uow:
            source = await uow.sources.get(source_id)
            if source is None:
                raise NotFoundError(f"Source {source_id} not found")

            if delete_jobs:
                await uow.jobs.delete_by_source(source_id)

            source.last_processed_id = None
            source.last_checked_at = None
            source.last_error = None
            source.error_count = 0
            source.updated_at = utcnow()
            updated = await uow.sources.update(source)
            await uow.commit()
            return updated

    async def validate_source(self, source_id: int) -> None:
        source = await self.get_source(source_id)
        checked_at = utcnow()
        try:
            adapter = self._registry.get(source.source_type)
            await adapter.validate(source)
        except Exception as exc:  # noqa: BLE001 - recorded and re-raised
            message = _error_text(exc)
            try:
                async with self._uow_factory() as uow:
                    await uow.sources.record_failure(
                        source_id, error=message, checked_at=checked_at
                    )
                    await uow.commit()
            except Exception:  # noqa: BLE001 - do not mask the adapter error
                self._logger.exception(
                    "Could not persist validation error for source %s", source.name
                )
            raise

        # Success clears the error state without touching the cursor.
        async with self._uow_factory() as uow:
            await uow.sources.save_progress(
                source_id,
                last_processed_id=source.last_processed_id,
                checked_at=checked_at,
            )
            await uow.commit()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _require_dialog_provider(self) -> DialogProvider:
        if self._dialog_provider is None:
            raise ValidationError(
                "Telegram account is not configured; dialogs are unavailable"
            )
        return self._dialog_provider

    async def _resolve_dialog(
        self, provider: DialogProvider, identifier: str
    ) -> DialogInfo:
        try:
            return await provider.resolve_dialog(identifier)
        except DomainError:
            raise
        except Exception as exc:  # noqa: BLE001 - translate adapter failures
            raise SourceUnavailableError(
                f"Could not resolve Telegram dialog {identifier!r}: {exc}"
            ) from exc

    async def _ensure_unique(
        self, source_type: SourceType, identifier: str
    ) -> None:
        async with self._uow_factory() as uow:
            existing = await uow.sources.get_by_identifier(source_type, identifier)
        if existing is not None:
            raise ConflictError(
                f"Source {identifier!r} ({source_type.value}) already exists"
            )

    async def _insert(self, source: Source) -> Source:
        async with self._uow_factory() as uow:
            existing = await uow.sources.get_by_identifier(
                source.source_type, source.identifier
            )
            if existing is not None:
                raise ConflictError(
                    f"Source {source.identifier!r} ({source.source_type.value}) "
                    "already exists"
                )
            try:
                created = await uow.sources.add(source)
            except ConflictError as exc:
                raise ConflictError(
                    f"Source {source.identifier!r} ({source.source_type.value}) "
                    "already exists"
                ) from exc
            await uow.commit()
            return created
