"""Turn raw feed entries into cleaned, categorised, de-duplicated items."""

from __future__ import annotations

import calendar
import html
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .config import AUTO, Config, Source
from .fetch import FetchResult
from .models import Item

SUMMARY_MAX_CHARS = 400

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_ARXIV_PREFIX_RE = re.compile(r"^arXiv:\S+\s+Announce Type:\s*\S+\s*(Abstract:\s*)?", re.IGNORECASE)
_ARXIV_VERSION_RE = re.compile(r"^(/abs/.+?)v\d+$")
_TRACKING_PARAMS = re.compile(r"^(utm_.*|ref|source|fbclid|gclid|mc_cid|mc_eid)$", re.IGNORECASE)


def clean_text(text: str) -> str:
    text = _TAG_RE.sub(" ", text or "")
    return _WS_RE.sub(" ", html.unescape(text)).strip()


def truncate(text: str, limit: int = SUMMARY_MAX_CHARS) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:.")
    return cut + "…"


def normalize_link(url: str) -> str:
    """Canonical form of a URL, used to spot the same article from two sources."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/") or "/"
    if host.endswith("arxiv.org"):
        host = "arxiv.org"
        path = path.replace("/pdf/", "/abs/", 1)
        path = _ARXIV_VERSION_RE.sub(r"\1", path)
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING_PARAMS.match(k)])
    return urlunsplit(("https", host, path, query, ""))


def _title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def _entry_date(entry, fallback: datetime) -> datetime:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        value = entry.get(key)
        if value:
            return datetime.fromtimestamp(calendar.timegm(value), tz=timezone.utc)
    return fallback


def entry_to_item(entry, source: Source, config: Config, now: datetime) -> Item | None:
    title = clean_text(entry.get("title", ""))
    link = (entry.get("link") or "").strip()
    if not title or not link:
        return None

    announce = str(entry.get("arxiv_announce_type", "")).lower()
    if config.settings.skip_arxiv_replacements and announce.startswith("replace"):
        return None

    raw_summary = entry.get("summary") or entry.get("description") or ""
    summary = _ARXIV_PREFIX_RE.sub("", clean_text(raw_summary))

    if source.category == AUTO:
        haystack = f"{title} {summary}"
        categories = {cid for cid, c in config.categories.items() if c.matches(haystack)}
        if not categories:
            return None
    else:
        categories = {source.category}
        categories |= {cid for cid, c in config.categories.items() if c.matches(title)}

    published = min(_entry_date(entry, now), now)  # clamp future-dated entries
    return Item(
        id=normalize_link(link),
        title=title,
        link=link,
        summary=truncate(summary),
        published=published,
        sources=[source.name],
        categories=categories,
    )


def build_items(
    results: list[FetchResult],
    config: Config,
    now: datetime | None = None,
    previous: list[Item] | None = None,
) -> list[Item]:
    """Combine fresh entries with items from the previous build, newest first.

    Carrying previous items forward means a source that is briefly down (or an
    arXiv listing that has rolled over) does not make its items vanish.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=config.settings.max_age_days)

    fresh: list[Item] = []
    for result in results:
        for entry in result.entries[: config.settings.max_items_per_source]:
            item = entry_to_item(entry, result.source, config, now)
            if item:
                fresh.append(item)

    by_link: dict[str, Item] = {}
    by_title: dict[str, Item] = {}
    # Fresh items first so their metadata wins; previous ones only fill gaps.
    for item in fresh + list(previous or []):
        if item.published < cutoff:
            continue
        item.categories &= config.categories.keys()
        if not item.categories:
            continue
        tkey = _title_key(item.title)
        existing = by_link.get(item.id) or by_title.get(tkey)
        if existing:
            existing.merge(item)
            continue
        by_link[item.id] = item
        if tkey:
            by_title[tkey] = item

    return sorted(by_link.values(), key=lambda i: i.published, reverse=True)
