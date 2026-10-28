"""Load and validate feeds.yaml."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

AUTO = "auto"


@dataclass
class Category:
    id: str
    title: str
    keywords: list[str]
    pattern: re.Pattern | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.keywords:
            # All-caps acronyms match case-sensitively so "AI" doesn't match "Ai Weiwei".
            alternatives = "|".join(
                f"(?-i:{re.escape(k)})" if k.isupper() else re.escape(k)
                for k in sorted(self.keywords, key=len, reverse=True)
            )
            # Allow a trailing plural "s" so "LLM" also matches "LLMs".
            self.pattern = re.compile(rf"\b(?:{alternatives})s?\b", re.IGNORECASE)

    def matches(self, text: str) -> bool:
        return bool(self.pattern and self.pattern.search(text))


@dataclass
class Source:
    name: str
    url: str
    category: str
    homepage: str = ""


@dataclass
class Settings:
    title: str = "QC · AI · ML Feed"
    description: str = ""
    site_url: str = ""
    max_age_days: int = 14
    max_items_per_source: int = 40
    max_items_per_feed: int = 200
    skip_arxiv_replacements: bool = True
    request_timeout: int = 20
    user_agent: str = "QC-AI-ML-RSS-Feed/1.0"


@dataclass
class Config:
    settings: Settings
    categories: dict[str, Category]
    sources: list[Source]


def load_config(path: str | Path) -> Config:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}

    settings = Settings(**(raw.get("settings") or {}))
    if settings.site_url and not settings.site_url.endswith("/"):
        settings.site_url += "/"

    categories = {
        cid: Category(id=cid, title=c.get("title", cid), keywords=list(c.get("keywords") or []))
        for cid, c in (raw.get("categories") or {}).items()
    }
    if not categories:
        raise ValueError("config must define at least one category")

    sources = []
    for s in raw.get("sources") or []:
        source = Source(**s)
        if source.category != AUTO and source.category not in categories:
            raise ValueError(f"source {source.name!r} has unknown category {source.category!r}")
        sources.append(source)
    if not sources:
        raise ValueError("config must define at least one source")

    return Config(settings=settings, categories=categories, sources=sources)
