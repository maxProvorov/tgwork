"""Domain services."""

from app.domain.services.filtering import (
    FilterDecision,
    KeywordFilter,
    KeywordRule,
    build_filter,
    build_rules,
    matches_keyword,
)
from app.domain.services.text import (
    compact,
    compute_content_hash,
    make_title,
    normalize_text,
    remove_urls,
    strip_html,
)
from app.domain.services.scan import (
    SCAN_SINCE_KEY,
    SCAN_UNTIL_KEY,
    ScanWindow,
    format_scan_bound,
    parse_scan_bound,
    scan_window_from_config,
)

__all__ = [
    "FilterDecision",
    "KeywordFilter",
    "KeywordRule",
    "SCAN_SINCE_KEY",
    "SCAN_UNTIL_KEY",
    "ScanWindow",
    "build_filter",
    "build_rules",
    "compact",
    "compute_content_hash",
    "format_scan_bound",
    "make_title",
    "matches_keyword",
    "normalize_text",
    "parse_scan_bound",
    "remove_urls",
    "scan_window_from_config",
    "strip_html",
]
