"""Text normalisation helpers used by filtering and deduplication."""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from html.parser import HTMLParser

_WHITESPACE_RE = re.compile(r"\s+")
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        if tag in {"script", "style"}:
            self._skip_depth += 1
        elif tag in {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self._skip_depth:
            self._skip_depth -= 1
        elif tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._parts.append(data)

    def text(self) -> str:
        return "".join(self._parts)


def strip_html(value: str | None) -> str:
    """Convert an HTML fragment to plain text without external dependencies."""
    if not value:
        return ""
    if "<" not in value:
        return html.unescape(value)
    parser = _TextExtractor()
    try:
        parser.feed(value)
        parser.close()
        result = parser.text()
    except Exception:  # pragma: no cover - malformed markup fallback
        result = re.sub(r"<[^>]+>", " ", value)
    return html.unescape(result)


def normalize_text(value: str | None) -> str:
    """Normalise text for case-insensitive, script-independent matching.

    * Unicode NFKC (full-width characters, ligatures);
    * case folding (Latin + Cyrillic);
    * ``ё`` is folded to ``е`` so users do not need to add both spellings;
    * whitespace is collapsed.
    """
    if not value:
        return ""
    result = unicodedata.normalize("NFKC", value).casefold()
    result = result.replace("ё", "е")
    return _WHITESPACE_RE.sub(" ", result).strip()


def compact(value: str | None, limit: int = 120) -> str:
    """Collapse whitespace and truncate on a word boundary."""
    text = _WHITESPACE_RE.sub(" ", (value or "").strip())
    if len(text) <= limit:
        return text
    cut = text[: limit + 1]
    if " " in cut[:limit]:
        cut = cut[:limit].rsplit(" ", 1)[0]
    else:
        cut = cut[:limit]
    return cut.rstrip(" ,.;:-") + "…"


def make_title(text: str | None, limit: int = 120) -> str:
    """Build a human-readable title from a message/description."""
    if not text:
        return "Без названия"
    plain = strip_html(text)
    for line in plain.splitlines():
        candidate = line.strip().lstrip("#*•-— ").strip()
        if candidate:
            return compact(candidate, limit)
    return "Без названия"


def compute_content_hash(
    title: str | None, description: str | None, url: str | None = None
) -> str:
    """Stable fingerprint used as a fallback deduplication key.

    The source is intentionally not part of the hash: the same offer arriving
    through two feeds should be stored (and notified) only once.  When a
    description is absent, the URL is used to avoid collisions between jobs
    that share a generic title.
    """
    title_norm = normalize_text(strip_html(title))
    description_norm = normalize_text(strip_html(description))
    if description_norm:
        material = f"{title_norm}\n{description_norm}"
    else:
        material = f"{title_norm}\n{normalize_text(url)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def remove_urls(value: str) -> str:
    return _URL_RE.sub(" ", value)
