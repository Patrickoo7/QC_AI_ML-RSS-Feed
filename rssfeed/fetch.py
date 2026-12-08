"""Download and parse source feeds concurrently."""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from urllib.parse import urlparse

import feedparser
import requests

from .config import Settings, Source

log = logging.getLogger(__name__)

# Temporary failures (rate limits, overloaded servers, dropped connections) are tried
# again after these waits; a "Retry-After" header from the server wins, up to a cap.
RETRY_STATUS = {429, 500, 502, 503, 504}
RETRY_WAITS = (5, 20)
MAX_RETRY_AFTER = 30
# arXiv's search API asks for at most one request every 3 seconds, so its sources are
# fetched one at a time (alongside the other sources, which are fetched in parallel).
ARXIV_API_HOST = "export.arxiv.org"
ARXIV_API_GAP = 3.0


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


def retry_after(resp: requests.Response) -> float | None:
    """Seconds the server asks us to wait (only the number-of-seconds form), capped."""
    value = resp.headers.get("Retry-After", "").strip()
    return min(float(value), MAX_RETRY_AFTER) if value.isdigit() else None


def get_with_retries(url: str, settings: Settings, name: str = "", **kwargs) -> requests.Response:
    """GET that tries again after a rate limit, a server error or a dropped connection."""
    attempts = len(RETRY_WAITS) + 1
    for attempt in range(attempts):
        last = attempt == attempts - 1
        try:
            resp = requests.get(url, timeout=settings.request_timeout, **kwargs)
        except (requests.Timeout, requests.ConnectionError) as exc:
            if last:
                raise
            log.info("%-40s %s; retrying in %ds", name or url, type(exc).__name__, RETRY_WAITS[attempt])
            time.sleep(RETRY_WAITS[attempt])
            continue
        if resp.status_code in RETRY_STATUS and not last:
            wait = retry_after(resp)
            wait = RETRY_WAITS[attempt] if wait is None else wait
            log.info("%-40s HTTP %d; retrying in %ds", name or url, resp.status_code, wait)
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp
    raise AssertionError("unreachable")


def fetch_source(source: Source, settings: Settings) -> FetchResult:
    try:
        resp = get_with_retries(
            source.url, settings, source.name,
            headers={"User-Agent": settings.user_agent, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"},
        )
        entries = parse_feed(resp.content)
        log.info("%-40s %3d entries", source.name, len(entries))
        return FetchResult(source, entries)
    except Exception as exc:  # one broken source must not break the whole build
        log.warning("%-40s FAILED: %s", source.name, exc)
        return FetchResult(source, error=str(exc))


def fetch_all(sources: list[Source], settings: Settings, workers: int = 8) -> list[FetchResult]:
    """Fetch every source; results are in the same order as `sources`."""
    one_at_a_time = [n for n, s in enumerate(sources) if urlparse(s.url).hostname == ARXIV_API_HOST]
    results: dict[int, FetchResult] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {n: pool.submit(fetch_source, s, settings)
                   for n, s in enumerate(sources) if n not in one_at_a_time}
        for k, n in enumerate(one_at_a_time):
            if k:
                time.sleep(ARXIV_API_GAP)
            results[n] = fetch_source(sources[n], settings)
        results.update({n: f.result() for n, f in futures.items()})
    return [results[n] for n in range(len(sources))]
