from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Item:
    id: str
    title: str
    link: str
    summary: str
    published: datetime
    sources: list[str] = field(default_factory=list)
    categories: set[str] = field(default_factory=set)

    def merge(self, other: Item) -> None:
        """Fold a duplicate of this item (e.g. an arXiv cross-listing) into it."""
        self.categories |= other.categories
        for s in other.sources:
            if s not in self.sources:
                self.sources.append(s)
        if other.published < self.published:
            self.published = other.published
        if len(other.summary) > len(self.summary):
            self.summary = other.summary

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "link": self.link,
            "summary": self.summary,
            "published": self.published.isoformat(),
            "sources": self.sources,
            "categories": sorted(self.categories),
        }

    @classmethod
    def from_dict(cls, d: dict) -> Item:
        return cls(
            id=d["id"],
            title=d["title"],
            link=d["link"],
            summary=d.get("summary", ""),
            published=datetime.fromisoformat(d["published"]),
            sources=list(d.get("sources") or []),
            categories=set(d.get("categories") or []),
        )
