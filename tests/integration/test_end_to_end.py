"""End-to-end collection test with a real temporary SQLite database.

The RSS adapter is real; only the HTTP transport is replaced with
``httpx.MockTransport``.  No test here opens a socket, starts Telegram or
sleeps, so it can run on a machine without credentials.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx

from app.application.use_cases import (
    CollectionService,
    JobService,
    KeywordService,
    SettingsService,
    SourceService,
    StatsService,
)
from app.domain.entities import RunStatus, Source, SourceType
from app.domain.interfaces import JobNotification
from app.infrastructure.database import Database
from app.infrastructure.sources.registry import SourceRegistryImpl
from app.infrastructure.sources.rss.adapter import RssSource

FEED_URL = "https://feeds.example.test/jobs.xml"

# 3 entries: one matching keyword, one non-matching, one duplicate content with
# a different GUID/link.  The duplicate must not create a second job.
FEED_A = """\
<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Test jobs</title>
    <link>https://feeds.example.test/</link>
    <description>Test feed</description>
    <item>
      <title>Python developer</title>
      <link>https://feeds.example.test/jobs/1</link>
      <guid isPermaLink="false">job-1</guid>
      <description><![CDATA[Remote Python role]]></description>
      <pubDate>Mon, 01 Dec 2026 10:00:00 +0000</pubDate>
    </item>
    <item>
      <title>Java developer</title>
      <link>https://feeds.example.test/jobs/2</link>
      <guid isPermaLink="false">job-2</guid>
      <description><![CDATA[Backend role]]></description>
      <pubDate>Mon, 01 Dec 2026 10:05:00 +0000</pubDate>
    </item>
    <item>
      <title>Python developer</title>
      <link>https://feeds.example.test/jobs/3</link>
      <guid isPermaLink="false">job-3</guid>
      <description><![CDATA[Remote Python role]]></description>
      <pubDate>Mon, 01 Dec 2026 10:10:00 +0000</pubDate>
    </item>
  </channel>
</rss>
"""

# After the first run the cursor is 10:10.  This feed adds the same offer text
# again with a newer date and a new GUID: the adapter fetches it, but the global
# content hash must stop it from being inserted or notified twice.
FEED_B = FEED_A.replace(
    "</channel>",
    """\
    <item>
      <title>Python developer</title>
      <link>https://feeds.example.test/jobs/4</link>
      <guid isPermaLink="false">job-4</guid>
      <description><![CDATA[Remote Python role]]></description>
      <pubDate>Mon, 01 Dec 2026 11:00:00 +0000</pubDate>
    </item>
  </channel>""",
)


class FeedServer:
    """Deterministic mock RSS server with request accounting."""

    def __init__(self, responses: list[str] | None = None) -> None:
        self.responses = list(responses or [FEED_A, FEED_A, FEED_B])
        self.urls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        index = min(len(self.urls) - 1, len(self.responses) - 1)
        return httpx.Response(
            200,
            text=self.responses[index],
            headers={"content-type": "application/rss+xml; charset=utf-8"},
        )


class RecordingNotifier:
    """Minimal ``Notifier`` implementation that records delivered messages."""

    def __init__(self) -> None:
        self.notifications: list[JobNotification] = []
        self.texts: list[str] = []

    async def notify_job(self, notification: JobNotification) -> bool:
        self.notifications.append(notification)
        return True

    async def notify_text(self, text: str) -> bool:
        self.texts.append(text)
        return True


def _database_url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path}"


def _http_client(server: FeedServer) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(server.handler),
        headers={"User-Agent": "test-agent"},
        timeout=5,
        follow_redirects=True,
    )


def _services(
    database: Database,
    http: httpx.AsyncClient,
    notifier: RecordingNotifier,
) -> SimpleNamespace:
    registry = SourceRegistryImpl([RssSource(http)])
    return SimpleNamespace(
        registry=registry,
        sources=SourceService(database.uow, registry),
        keywords=KeywordService(database.uow),
        jobs=JobService(database.uow),
        settings=SettingsService(database.uow),
        stats=StatsService(database.uow),
        collection=CollectionService(
            database.uow,
            registry,
            notifier,
            limit_per_source=50,
        ),
    )


async def test_rss_collection_is_durable_and_isolates_a_broken_source(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "aggregator.db"
    database = Database(_database_url(database_path))
    await database.migrate()

    server = FeedServer()
    http = _http_client(server)
    notifier = RecordingNotifier()
    services = _services(database, http, notifier)

    source_id: int
    job_id: int
    try:
        source = await services.sources.add_rss(FEED_URL, name="Example RSS")
        source_id = source.id or 0
        assert source_id > 0
        assert source.last_processed_id is None
        # add_rss downloads the feed once to validate it.
        assert server.urls == [FEED_URL]

        group = await services.keywords.create_group("Python")
        assert group.id is not None
        await services.keywords.add_keyword(group.id, "python")
        await services.settings.set_interval(45)
        await services.settings.set_notifications(True)

        summary = await services.collection.collect_all("manual")

        assert summary.sources_total == 1
        assert summary.sources_ok == 1
        assert summary.sources_failed == 0
        assert summary.items_fetched == 3
        assert summary.items_new == 1
        assert summary.notifications_sent == 1
        assert summary.failures == []
        assert server.urls == [FEED_URL, FEED_URL]

        stored_source = await services.sources.get_source(source_id)
        assert stored_source.last_processed_id == "2026-12-01T10:10:00+00:00"
        assert stored_source.last_error is None
        assert stored_source.error_count == 0

        new_jobs = await services.jobs.list_new(limit=10)
        assert len(new_jobs) == 1
        job = new_jobs[0].job
        job_id = job.id or 0
        assert job.external_id == "job-1"
        assert job.title == "Python developer"
        assert job.description == "Remote Python role"
        assert job.matched_keywords == ["python"]
        assert job.is_notified is True
        assert new_jobs[0].source_name == "Example RSS"

        assert len(notifier.notifications) == 1
        notification = notifier.notifications[0]
        assert notification.job.id == job_id
        assert notification.source_name == "Example RSS"
        assert notification.source_type == SourceType.RSS

        runs = await services.stats.recent_runs(limit=10)
        assert len(runs) == 1
        assert runs[0].status == RunStatus.SUCCESS
        assert runs[0].trigger == "manual"
        assert runs[0].items_fetched == 3
        assert runs[0].items_new == 1
        assert runs[0].error_message is None
    finally:
        await http.aclose()
        await database.dispose()

    # The file-backed database survives a complete engine restart.
    restarted = Database(_database_url(database_path))
    await restarted.migrate()
    http2 = _http_client(server)
    notifier2 = RecordingNotifier()
    services2 = _services(restarted, http2, notifier2)
    try:
        sources = await services2.sources.list_sources()
        assert [item.id for item in sources] == [source_id]
        assert sources[0].last_processed_id == "2026-12-01T10:10:00+00:00"

        groups = await services2.keywords.list_groups()
        assert [group.name for group in groups] == ["Python"]
        assert groups[0].id is not None
        words = await services2.keywords.list_keywords(groups[0].id)
        assert [word.value for word in words] == ["python"]

        settings = await services2.settings.get()
        assert settings.interval_minutes == 45
        assert settings.notifications_enabled is True

        jobs_after_restart = await services2.jobs.list_new(limit=10)
        assert [item.job.id for item in jobs_after_restart] == [job_id]
        assert jobs_after_restart[0].job.is_notified is True

        # A second active source has no registered adapter.  Its failure must be
        # recorded while the RSS source still succeeds in the same cycle.
        async with restarted.uow() as uow:
            broken = await uow.sources.add(
                Source(
                    name="Broken Telegram chat",
                    source_type=SourceType.TELEGRAM,
                    identifier="@broken",
                )
            )
            await uow.commit()
        assert broken.id is not None
        broken_id = broken.id

        summary2 = await services2.collection.collect_all("manual")

        assert summary2.sources_total == 2
        assert summary2.sources_ok == 1
        assert summary2.sources_failed == 1
        assert summary2.items_fetched == 2
        assert summary2.items_new == 0
        assert summary2.notifications_sent == 0
        assert len(summary2.failures) == 1
        assert summary2.failures[0].source_id == broken_id
        assert "No adapter" in summary2.failures[0].error

        # Only the single job from the first run exists; the newer duplicate and
        # the cursor-timestamp overlap were fetched (items_fetched == 2) but not
        # stored or notified again.
        assert len(await services2.jobs.list_new(limit=10)) == 1
        assert notifier2.notifications == []

        rss_source = await services2.sources.get_source(source_id)
        assert rss_source.last_processed_id == "2026-12-01T11:00:00+00:00"
        assert rss_source.last_error is None
        assert rss_source.error_count == 0

        broken_source = await services2.sources.get_source(broken_id)
        assert broken_source.last_error is not None
        assert "No adapter" in broken_source.last_error
        assert broken_source.error_count == 1
        assert broken_source.last_processed_id is None

        runs = await services2.stats.recent_runs(limit=10)
        assert len(runs) == 3
        by_source: dict[int, list] = {}
        for run in runs:
            by_source.setdefault(run.source_id, []).append(run)
        assert {run.status for run in by_source[source_id]} == {
            RunStatus.SUCCESS
        }
        assert len(by_source[source_id]) == 2
        assert len(by_source[broken_id]) == 1
        assert by_source[broken_id][0].status == RunStatus.ERROR
        assert "No adapter" in (by_source[broken_id][0].error_message or "")

        assert server.urls == [FEED_URL, FEED_URL, FEED_URL]
    finally:
        await http2.aclose()
        await restarted.dispose()


async def test_disabled_notifications_save_jobs_without_sending(
    tmp_path: Path,
) -> None:
    database = Database(_database_url(tmp_path / "disabled.db"))
    await database.migrate()
    server = FeedServer([FEED_A, FEED_A])
    http = _http_client(server)
    notifier = RecordingNotifier()
    services = _services(database, http, notifier)

    try:
        await services.sources.add_rss(FEED_URL, name="Example RSS")
        group = await services.keywords.create_group("Python")
        assert group.id is not None
        await services.keywords.add_keyword(group.id, "python")
        await services.settings.set_notifications(False)

        summary = await services.collection.collect_all("manual")

        assert summary.items_fetched == 3
        assert summary.items_new == 1
        assert summary.notifications_sent == 0
        assert notifier.notifications == []

        jobs = await services.jobs.list_new(limit=10)
        assert len(jobs) == 1
        assert jobs[0].job.is_notified is True
        runs = await services.stats.recent_runs(limit=10)
        assert runs[0].status == RunStatus.SUCCESS
        assert runs[0].items_new == 1

        # Re-running the same feed does not duplicate or retroactively notify.
        # The entry at the cursor timestamp is re-checked as overlap.
        second = await services.collection.collect_all("manual")
        assert second.items_fetched == 1
        assert second.items_new == 0
        assert second.notifications_sent == 0
        assert len(await services.jobs.list_new(limit=10)) == 1
        assert notifier.notifications == []
    finally:
        await http.aclose()
        await database.dispose()
