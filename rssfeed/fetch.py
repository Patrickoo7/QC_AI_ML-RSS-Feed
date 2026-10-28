"""Download and parse source feeds concurrently."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import feedparser
import requests

from .config import Settings, Source

log = logging.getLogger(__name__)


@dataclass
class FetchResult:
    source: Source
    entries: list = field(default_factory=list)
    error: str | None = None


def parse_feed(content: bytes | str) -> list:
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        raise ValueError(f"could not parse feed: {parsed.bozo_exception}")
    return list(parsed.entries)


def fetch_source(source: Source, settings: Settings) -> FetchResult:
    try:
        resp = requests.get(
            source.url,
            timeout=settings.request_timeout,
            headers={"User-Agent": settings.user_agent, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"},
        )
        resp.raise_for_status()
        entries = parse_feed(resp.content)
        log.info("%-40s %3d entries", source.name, len(entries))
        return FetchResult(source, entries)
    except Exception as exc:  # one broken source must not break the whole build
        log.warning("%-40s FAILED: %s", source.name, exc)
        return FetchResult(source, error=str(exc))


def fetch_all(sources: list[Source], settings: Settings, workers: int = 8) -> list[FetchResult]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda s: fetch_source(s, settings), sources))
