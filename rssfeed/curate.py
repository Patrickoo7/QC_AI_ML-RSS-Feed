"""Sort items into sections, score them and pick the day's edition.

Everything here is deterministic keyword scoring: no API calls, so it's free
and easy to test. The AI model only writes summaries for what gets picked.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from .config import ANY, Config, Keywords, Section
from .models import Item

BREAKTHROUGH = Keywords([
    "breakthrough", "first", "record", "milestone", "demonstrate", "demonstrated",
    "demonstrates", "outperform", "outperforms", "state-of-the-art", "surpass", "surpasses",
    "beats", "unprecedented", "world's", "landmark",
])


@dataclass
class Edition:
    date: str                                   # YYYY-MM-DD in the configured time zone
    generated: datetime
    top: list[Item] = field(default_factory=list)
    sections: dict[str, list[Item]] = field(default_factory=dict)   # curated picks
    more: dict[str, list[Item]] = field(default_factory=dict)       # everything else, titles only
    hidden: int = 0                             # low-ranked items left out entirely
    hidden_ids: list[str] = field(default_factory=list, repr=False)  # not stored; marked as seen
    opportunities: list[dict] = field(default_factory=list)  # new QEC opportunities (Opportunity dicts)
    opportunities_more: int = 0                              # further new ones, only on the tracker
    digest: str = ""                                         # id of the weekly digest published with it

    def picked(self) -> list[Item]:
        return self.top + [i for items in self.sections.values() for i in items]

    def all_items(self) -> list[Item]:
        return self.picked() + [i for items in self.more.values() for i in items]

    def to_dict(self) -> dict:
        return {
            "date": self.date,
            "generated": self.generated.isoformat(),
            "top": [i.to_dict() for i in self.top],
            "sections": {k: [i.to_dict() for i in v] for k, v in self.sections.items()},
            "more": {k: [i.to_dict() for i in v] for k, v in self.more.items()},
            "hidden": self.hidden,
            "opportunities": self.opportunities,
            "opportunities_more": self.opportunities_more,
            **({"digest": self.digest} if self.digest else {}),
        }

    @classmethod
    def from_dict(cls, d: dict) -> Edition:
        return cls(
            date=d["date"],
            generated=datetime.fromisoformat(d["generated"]),
            top=[Item.from_dict(i) for i in d.get("top", [])],
            sections={k: [Item.from_dict(i) for i in v] for k, v in d.get("sections", {}).items()},
            more={k: [Item.from_dict(i) for i in v] for k, v in d.get("more", {}).items()},
            hidden=d.get("hidden", 0),
            opportunities=d.get("opportunities", []),
            opportunities_more=d.get("opportunities_more", 0),
            digest=d.get("digest", ""),
        )


def _fits(section: Section, item: Item) -> bool:
    return (section.topic in (ANY, item.topic)) and (not section.kinds or item.kind in section.kinds)


def classify(item: Item, config: Config) -> str:
    """The first section, in config order, that fits the item.

    A keyword section takes the item if its keywords match; a source's own
    `section` hint counts as a match; a section without keywords takes
    whatever is left for its topic.
    """
    hints = {s.name: s.section for s in config.sources if s.section}
    hinted = {hints[n] for n in item.sources if n in hints}
    body = item.text or item.excerpt
    for section in config.sections:
        if not _fits(section, item):
            continue
        if section.id in hinted or not section.keywords or section.matches(item.title, body):
            return section.id
    return ""


def score(item: Item, config: Config, now: datetime) -> float:
    """Higher is more interesting. Each part is small and documented in the README."""
    weights = {s.name: s.weight for s in config.sources}
    section = config.section(item.section) if item.section else None
    text = f"{item.title} {item.text or item.excerpt}"

    value = section.weight if section else 0.0
    value += max((weights.get(n, 0.0) for n in item.sources), default=0.0)
    # How on-topic: keyword hits for the item's topic, capped.
    value += min(config.topics[item.topic].count(text) * 0.3, 1.5)
    if section and section.keywords:
        value += min(section.keywords.count(text) * 0.3, 1.5)
    # Breakthrough language, mostly in the title.
    value += 1.0 if BREAKTHROUGH.matches(item.title) else (0.3 if BREAKTHROUGH.matches(text) else 0.0)
    # Cross-listed in several sources.
    value += 0.5 * (len(item.sources) - 1)
    # Recency, 0..1 across the age window.
    age_days = (now - item.published).total_seconds() / 86400
    value += max(0.0, 1.0 - age_days / max(config.settings.max_age_days, 1))
    return value


def _cap_per_source(items: list[Item], config: Config) -> tuple[list[Item], list[Item]]:
    """Keep each source's N best items (arXiv lists hundreds a day); return (kept, dropped).

    Items of a `show_all` section (quantum error correction) are always kept.
    """
    limit = config.settings.max_items_per_source
    show_all = {s.id for s in config.sections if s.show_all}
    taken: Counter = Counter()
    kept, dropped = [], []
    for item in items:
        if item.section in show_all:
            kept.append(item)
            continue
        primary = item.sources[0]
        taken[primary] += 1
        (kept if taken[primary] <= limit else dropped).append(item)
    return kept, dropped


def build_edition(items: list[Item], seen: set[str], config: Config, now: datetime) -> Edition:
    ed = config.edition
    date = now.astimezone(config.settings.tz).date().isoformat()

    candidates = []
    for item in items:
        if item.id in seen:
            continue
        item.section = classify(item, config)
        if not item.section:
            continue
        item.score = score(item, config, now)
        candidates.append(item)
    candidates.sort(key=lambda i: (-i.score, i.title))
    candidates, dropped = _cap_per_source(candidates, config)

    per_source: Counter = Counter()

    def take(item: Item) -> bool:
        if per_source[item.sources[0]] >= ed.max_picks_per_source:
            return False
        per_source[item.sources[0]] += 1
        return True

    edition = Edition(date=date, generated=now, hidden=len(dropped), hidden_ids=[i.id for i in dropped])
    used: set[str] = set()

    top_sections: Counter = Counter()
    for item in candidates:
        if len(edition.top) >= ed.top_picks:
            break
        if top_sections[item.section] < ed.max_top_per_section and take(item):
            top_sections[item.section] += 1
            edition.top.append(item)
            used.add(item.id)

    for section in config.sections:
        chosen = []
        for item in candidates:
            if len(chosen) >= section.picks:
                break
            if item.section == section.id and item.id not in used and take(item):
                chosen.append(item)
                used.add(item.id)
        if chosen:
            edition.sections[section.id] = chosen

    for section in config.sections:
        rest = [i for i in candidates if i.section == section.id and i.id not in used]
        if rest:
            edition.more[section.id] = rest
    return edition
