"""The weekly digest: every item of one section (quantum error correction) from the
past week, grouped by theme, each with a one-line summary, plus a short overview.

Items come from the week's daily editions and from an arXiv search by submission
date, so papers that never made it into an edition (a failed run, a busy day) still
appear. An item is in at most one digest.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from urllib.parse import quote_plus

from .config import ANY, Config, Settings, Source
from .curate import Edition
from .fetch import ARXIV_API_GAP, get_with_retries, parse_feed
from .models import Item
from .process import entry_to_item, title_key, truncate
from .summarize import Providers, SummaryCache, first_sentence, summarize_brief

log = logging.getLogger(__name__)

ARXIV_API = "https://export.arxiv.org/api/query"
PAGE_SIZE = 100
MAX_RANGE_DAYS = 62

OVERVIEW_PROMPT = """\
You write a short weekly overview of new quantum error correction research and news for a \
technically literate reader who is not a specialist.

You get the week's items grouped by theme, each with its title and a one-line summary. Reply \
with only a JSON object, no other text:
{"overview": "..."}

- overview: 3-4 plain-English sentences on the main threads of the week and anything that \
stands out. Mention specific results only if they are in the given text. No lists, no markdown."""


@dataclass
class Digest:
    id: str                  # "2026-W49" for a weekly digest, "START_END" for a catch-up
    start: str               # first edition date covered (YYYY-MM-DD)
    end: str                 # last edition date covered
    generated: datetime
    title: str = "QEC weekly"
    overview: str = ""
    groups: list = field(default_factory=list)   # [(theme name, [Item, ...]), ...]

    @property
    def items(self) -> list[Item]:
        return [i for _, items in self.groups for i in items]

    def to_dict(self) -> dict:
        return {
            "id": self.id, "start": self.start, "end": self.end, "title": self.title,
            "generated": self.generated.isoformat(), "overview": self.overview,
            "groups": [{"name": name, "items": [i.to_dict() for i in items]} for name, items in self.groups],
        }

    @classmethod
    def from_dict(cls, d: dict) -> Digest:
        return cls(
            id=d["id"], start=d["start"], end=d["end"], title=d.get("title", "QEC weekly"),
            generated=datetime.fromisoformat(d["generated"]), overview=d.get("overview", ""),
            groups=[(g["name"], [Item.from_dict(i) for i in g.get("items", [])]) for g in d.get("groups", [])],
        )


def week_id(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def parse_range(text: str) -> tuple[date, date]:
    """"2026-11-06..2026-11-19" -> (start, end)."""
    m = re.fullmatch(r"\s*(\d{4}-\d{2}-\d{2})\s*\.\.\s*(\d{4}-\d{2}-\d{2})\s*", text or "")
    if not m:
        raise ValueError(f"digest range must look like 2026-11-06..2026-11-19, not {text!r}")
    start, end = date.fromisoformat(m.group(1)), date.fromisoformat(m.group(2))
    if end < start or (end - start).days > MAX_RANGE_DAYS:
        raise ValueError(f"digest range must run forwards and cover at most {MAX_RANGE_DAYS} days")
    return start, end


def fetch_arxiv(query: str, first: date, last: date, settings: Settings, max_papers: int) -> list:
    """Entries of the arXiv search for papers submitted from `first` to `last` (inclusive)."""
    search = f"{query} AND submittedDate:[{first:%Y%m%d}0000 TO {last:%Y%m%d}2359]"
    entries: list = []
    for offset in range(0, max_papers, PAGE_SIZE):
        if offset:
            time.sleep(ARXIV_API_GAP)
        url = (f"{ARXIV_API}?search_query={quote_plus(search, safe=':')}&sortBy=submittedDate"
               f"&sortOrder=descending&start={offset}&max_results={min(PAGE_SIZE, max_papers - offset)}")
        resp = get_with_retries(url, settings, "arXiv digest search", headers={"User-Agent": settings.user_agent})
        page = parse_feed(resp.content) if resp.content.strip() else []
        entries += page
        if len(page) < PAGE_SIZE:
            break
    return entries


def theme_of(item: Item, config: Config) -> str:
    """The first theme whose keywords are in the title, else the one mentioned most (at least twice) in the text."""
    themes = config.digest.themes
    for t in themes:
        if t.keywords.matches(item.title):
            return t.name
    text = item.text or item.excerpt
    hits, _, name = max(((t.keywords.count(text), -n, t.name) for n, t in enumerate(themes)),
                        default=(0, 0, ""))
    return name if hits >= 2 else config.digest.other_theme


def collect(config: Config, editions: list[Edition], start: date, end: date, entries: list,
            exclude: set[str], now: datetime) -> list[Item]:
    """The section's items from editions in [start, end] plus matching arXiv entries, de-duplicated."""
    section = config.section(config.digest.section)
    found: dict[str, Item] = {}
    titles: set[str] = set()

    def add(item: Item) -> None:
        key = title_key(item.title)
        if item.id in exclude or item.id in found or (key and key in titles):
            return
        found[item.id] = item
        titles.add(key)

    for edition in sorted(editions, key=lambda e: e.date):
        if start.isoformat() <= edition.date <= end.isoformat():
            for item in edition.all_items():
                if item.section == section.id:
                    add(Item.from_dict(item.to_dict()))      # a copy: editions stay as they were

    source = Source(name="arXiv", url=ARXIV_API, kind="paper",
                    topic=section.topic if section.topic != ANY else next(iter(config.topics)))
    for entry in entries:
        item = entry_to_item(entry, source, config, now)
        if not item or not section.matches(item.title, item.text):
            continue
        # These never went through the daily curation, so ask for a little more evidence.
        if not section.keywords.matches(item.title) and section.keywords.count(item.text) < section.min_hits + 1:
            continue
        item.section, item.link = section.id, item.id                # canonical https://arxiv.org/abs/ID
        add(item)
    return sorted(found.values(), key=lambda i: i.published, reverse=True)


def group(items: list[Item], config: Config) -> list[tuple[str, list[Item]]]:
    order = [t.name for t in config.digest.themes] + [config.digest.other_theme]
    groups: dict[str, list[Item]] = {name: [] for name in order}
    for item in items:
        groups[theme_of(item, config)].append(item)
    return [(name, groups[name]) for name in order if groups[name]]


def write_overview(groups, config: Config, providers: Providers, timeout: int) -> str:
    if not config.summaries.enabled or not providers.available():
        return ""
    payload = {"themes": [{"name": name, "items": [{"title": i.title, "summary": i.brief or truncate(i.excerpt, 200)}
                                                   for i in items[:15]]} for name, items in groups]}
    try:
        return str(providers.chat_json(OVERVIEW_PROMPT, payload, timeout).get("overview", "")).strip()
    except Exception as exc:
        log.warning("digest: no overview (%s)", exc)
        return ""


def build_digest(config: Config, digest_id: str, start: date, end: date, editions: list[Edition],
                 previous: list[Digest], providers: Providers, cache: SummaryCache, today: str, now: datetime,
                 use_ai: bool = True, fetch=None) -> Digest:
    d = config.digest
    fetch = fetch or fetch_arxiv
    weeks = max(1, -(-((end - start).days + 1) // 7))      # a catch-up over several weeks gets more room
    entries = []
    if d.arxiv_query:
        try:
            # Papers appear in an edition a day or more after submission.
            entries = fetch(d.arxiv_query, start - timedelta(days=2), end, config.settings, d.max_papers * weeks)
            log.info("digest: arXiv search found %d papers", len(entries))
        except Exception as exc:
            log.warning("digest: arXiv search failed (%s); using the editions only", exc)
    exclude = {i.id for p in previous for i in p.items}
    items = collect(config, editions, start, end, entries, exclude, now)
    for item in items:
        if not item.brief and item.summary:
            item.brief = first_sentence(item.summary)
    timeout = config.settings.request_timeout * 2
    summarize_brief(items, config.summaries, cache, today, providers,
                    max_requests=d.brief_max_requests * weeks if use_ai else 0, timeout=timeout)
    groups = group(items, config)
    for name, members in groups:
        log.info("digest: %s (%d): %s", name, len(members), " | ".join(i.title[:60] for i in members[:4]))
    overview = write_overview(groups, config, providers, timeout) if use_ai and items else ""
    return Digest(id=digest_id, start=start.isoformat(), end=end.isoformat(), generated=now, title=d.title,
                  overview=overview, groups=groups)


def due(config: Config, today: date, digests: list[Digest], rebuild: bool = False) -> tuple[str, date, date] | None:
    """(id, start, end) of the weekly digest if it should be built today."""
    d = config.digest
    if not d.enabled or today.weekday() != d.weekday:
        return None
    digest_id = week_id(today)
    if not rebuild and any(x.id == digest_id for x in digests):
        return None
    return digest_id, today - timedelta(days=6), today
