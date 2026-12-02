"""Tests for per-source scan windows."""

from __future__ import annotations

from datetime import datetime, timezone

from app.domain.services.scan import (
    ScanWindow,
    format_scan_bound,
    parse_scan_bound,
    scan_window_from_config,
)


def test_parse_scan_bound_accepts_iso_and_z() -> None:
    expected = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)

    assert parse_scan_bound("2026-12-01T10:00:00+00:00") == expected
    assert parse_scan_bound("2026-12-01T10:00:00Z") == expected
    assert parse_scan_bound("2026-12-01T13:00:00+03:00") == expected
    assert parse_scan_bound(None) is None
    assert parse_scan_bound("not a date") is None


def test_parse_scan_bound_naive_is_utc() -> None:
    assert parse_scan_bound("2026-12-01T10:00:00") == datetime(
        2026, 12, 1, 10, 0, tzinfo=timezone.utc
    )


def test_scan_window_contains_inclusive_bounds() -> None:
    since = datetime(2026, 12, 1, tzinfo=timezone.utc)
    until = datetime(2026, 12, 2, 23, 59, 59, tzinfo=timezone.utc)
    window = ScanWindow(since=since, until=until)

    assert window.contains(since) is True
    assert window.contains(until) is True
    assert window.contains(since.replace(day=30, month=11)) is False
    assert window.contains(until.replace(day=3)) is False
    # Undated items cannot be judged and are kept.
    assert window.contains(None) is True


def test_scan_window_from_config_and_format() -> None:
    since = datetime(2026, 12, 1, tzinfo=timezone.utc)
    window = scan_window_from_config(
        {"scan_since": format_scan_bound(since), "scan_until": "bad"}
    )

    assert window.since == since
    assert window.until is None
    assert window.is_set is True
    assert ScanWindow().is_set is False
