from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Item:
    id: str
    title: str
    link: str
    kind: str                  # paper / news / blog
    topic: str                 # quantum / ai
    published: datetime
    excerpt: str = ""          # short cleaned original text, shown when there's no plain-language summary
    text: str = ""             # longer cleaned original text, sent to the summariser (not stored)
    sources: list[str] = field(default_factory=list)
    section: str = ""
    score: float = 0.0
    summary: str = ""          # plain-language summary
    why: str = ""              # one line on why it matters
    brief: str = ""            # one-sentence summary, for items listed beyond the picks

    @property
    def pdf_link(self) -> str:
        if self.id.startswith("https://arxiv.org/abs/"):
            return self.id.replace("/abs/", "/pdf/", 1)
        return ""

    def merge(self, other: Item) -> None:
        """Fold a duplicate of this item (e.g. an arXiv cross-listing) into it."""
        for s in other.sources:
            if s not in self.sources:
                self.sources.append(s)
        if other.published < self.published:
            self.published = other.published
        if len(other.text) > len(self.text):
            self.text, self.excerpt = other.text, other.excerpt

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "link": self.link,
            "kind": self.kind,
            "topic": self.topic,
            "published": self.published.isoformat(),
            "excerpt": self.excerpt,
            "sources": self.sources,
            "section": self.section,
            "score": round(self.score, 2),
            "summary": self.summary,
            "why": self.why,
            **({"brief": self.brief} if self.brief else {}),
        }

    @classmethod
    def from_dict(cls, d: dict) -> Item:
        return cls(
            id=d["id"],
            title=d["title"],
            link=d["link"],
            kind=d.get("kind", "news"),
            topic=d.get("topic", ""),
            published=datetime.fromisoformat(d["published"]),
            excerpt=d.get("excerpt", ""),
            sources=list(d.get("sources") or []),
            section=d.get("section", ""),
            score=d.get("score", 0.0),
            summary=d.get("summary", ""),
            why=d.get("why", ""),
            brief=d.get("brief", ""),
        )
