"""Load and validate feeds.yaml."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

AUTO = "auto"
ANY = "any"
KINDS = {"paper", "news", "blog"}


class Keywords:
    """Whole-word keyword matcher. ALL-CAPS acronyms match case-sensitively,
    so "AI" doesn't match "Ai Weiwei"; a trailing plural "s" is allowed."""

    def __init__(self, words: list[str]):
        self.words = list(words or [])
        self.pattern = None
        if self.words:
            alternatives = "|".join(
                f"(?-i:{re.escape(k)})" if k.isupper() else re.escape(k)
                for k in sorted(self.words, key=len, reverse=True)
            )
            self.pattern = re.compile(rf"(?<!\w)(?:{alternatives})s?(?!\w)", re.IGNORECASE)

    def __bool__(self) -> bool:
        return self.pattern is not None

    def matches(self, text: str) -> bool:
        return bool(self.pattern and self.pattern.search(text))

    def count(self, text: str) -> int:
        return len(self.pattern.findall(text)) if self.pattern else 0


@dataclass
class Section:
    id: str
    title: str
    topic: str
    picks: int = 3
    weight: float = 0.0
    blurb: str = ""
    kinds: list[str] = field(default_factory=list)
    keywords: Keywords = field(default_factory=lambda: Keywords([]))
    min_hits: int = 1
    exclude_keywords: Keywords = field(default_factory=lambda: Keywords([]))
    show_all: bool = False       # list every item of the section (beyond its picks) with a one-line summary
    more_title: str = ""         # heading for that list

    def matches(self, title: str, body: str) -> bool:
        """Keyword match: a hit in the title always counts, otherwise the body needs min_hits.

        Exclusions look at the title only: boilerplate in a long description
        (e.g. a job ad mentioning "software") shouldn't veto a clear title.
        """
        if self.exclude_keywords.matches(title):
            return False
        return self.keywords.matches(title) or self.keywords.count(body) >= self.min_hits


@dataclass
class Source:
    name: str
    url: str
    kind: str
    topic: str
    homepage: str = ""
    weight: float = 0.0
    section: str = ""
    skip_titles: list[str] = field(default_factory=list)


@dataclass
class Settings:
    title: str = "QC · AI Daily Briefing"
    description: str = ""
    site_url: str = ""
    timezone: str = "UTC"
    max_age_days: int = 3
    max_items_per_source: int = 40
    skip_arxiv_replacements: bool = True
    request_timeout: int = 30
    user_agent: str = "QC-AI-Daily-Briefing/1.0"
    repo_url: str = ""             # the GitHub repository (for "check the daily run" links)
    ready_by: str = "05:45"        # local time by which today's edition should be out

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


@dataclass
class EditionSettings:
    top_picks: int = 5
    max_top_per_section: int = 2
    max_picks_per_source: int = 3
    feed_editions: int = 30
    seen_retention_days: int = 120


@dataclass
class ProviderSettings:
    """One OpenAI-compatible chat API."""
    name: str
    base_url: str
    api_key_env: str
    model: str = "auto"          # "auto": pick from the provider's model list using require/prefer
    require: str = ""            # with auto: model ids must contain this (e.g. ":free")
    prefer: list[str] = field(default_factory=list)
    fallback_model: str = ""     # used if the model list can't be read
    min_interval_seconds: float = 6.0


@dataclass
class SummarySettings:
    enabled: bool = True
    providers: list[ProviderSettings] = field(default_factory=list)
    batch_size: int = 5
    max_requests: int = 10
    brief_batch_size: int = 10    # one-line summaries (e.g. "More QEC papers today") per request
    brief_max_requests: int = 3   # per run

    def __post_init__(self) -> None:
        self.providers = [p if isinstance(p, ProviderSettings) else ProviderSettings(**p) for p in self.providers]


@dataclass
class ReaderSettings:
    """Services the page uses to fetch an article for "Read here" (tried in order)."""
    services: list[str] = field(default_factory=lambda: ["https://r.jina.ai/"])
    worker_url: str = ""         # optional own Cloudflare Worker, tried first


@dataclass
class AudioSettings:
    """The daily audio briefing (rssfeed/audio.py), read by Kokoro on GitHub's runner."""
    enabled: bool = False
    voice: str = "af_heart"        # Kokoro voice (same names as the page's HD voice)
    speed: float = 1.0
    bitrate_kbps: int = 48         # mono MP3; ~5 MB for 15 minutes
    keep_days: int = 7             # episodes kept on the site and in podcast.xml
    pause_seconds: float = 0.7     # silence between stories
    model: str = "kokoro-v1.0.onnx"
    voices: str = "voices-v1.0.bin"
    podcast_title: str = ""        # default: "<site title> (audio)"


@dataclass
class Theme:
    name: str
    keywords: Keywords


@dataclass
class DigestSettings:
    """The weekly digest of one section (quantum error correction), built on `weekday`."""
    enabled: bool = False
    section: str = "qec"
    title: str = "QEC weekly"
    weekday: int = 6               # 0 = Monday ... 6 = Sunday, in settings.timezone
    arxiv_query: str = ""          # arXiv API search; the submission-date range is added
    max_papers: int = 150          # at most this many papers from the arXiv search
    brief_max_requests: int = 8    # AI requests for one-line summaries per digest
    feed_digests: int = 12         # how many digests qec-weekly.xml carries
    themes: list = field(default_factory=list)
    other_theme: str = "Other work"

    def __post_init__(self) -> None:
        self.themes = [t if isinstance(t, Theme) else Theme(t["name"], Keywords(t.get("keywords")))
                       for t in self.themes]


@dataclass
class Config:
    settings: Settings
    edition: EditionSettings
    summaries: SummarySettings
    topics: dict[str, Keywords]
    sections: list[Section]
    sources: list[Source]
    reader: ReaderSettings = field(default_factory=ReaderSettings)
    digest: DigestSettings = field(default_factory=DigestSettings)
    audio: AudioSettings = field(default_factory=AudioSettings)

    def section(self, section_id: str) -> Section:
        return next(s for s in self.sections if s.id == section_id)


def load_config(path: str | Path) -> Config:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}

    settings = Settings(**(raw.get("settings") or {}))
    if settings.site_url and not settings.site_url.endswith("/"):
        settings.site_url += "/"
    settings.tz  # fail early on an unknown time zone

    topics = {tid: Keywords((t or {}).get("keywords")) for tid, t in (raw.get("topics") or {}).items()}
    if not topics:
        raise ValueError("config must define at least one topic")

    sections = []
    for s in raw.get("sections") or []:
        s = dict(s)
        section = Section(**{**s, "keywords": Keywords(s.get("keywords")),
                             "exclude_keywords": Keywords(s.get("exclude_keywords"))})
        if section.topic != ANY and section.topic not in topics:
            raise ValueError(f"section {section.id!r} has unknown topic {section.topic!r}")
        if set(section.kinds) - KINDS:
            raise ValueError(f"section {section.id!r} has unknown kinds {section.kinds}")
        sections.append(section)
    if not sections:
        raise ValueError("config must define at least one section")
    section_ids = {s.id for s in sections}
    if len(section_ids) != len(sections):
        raise ValueError("section ids must be unique")

    sources = []
    for s in raw.get("sources") or []:
        source = Source(**s)
        if source.topic != AUTO and source.topic not in topics:
            raise ValueError(f"source {source.name!r} has unknown topic {source.topic!r}")
        if source.kind not in KINDS:
            raise ValueError(f"source {source.name!r} has unknown kind {source.kind!r}")
        if source.section and source.section not in section_ids:
            raise ValueError(f"source {source.name!r} has unknown section {source.section!r}")
        sources.append(source)
    if not sources:
        raise ValueError("config must define at least one source")

    digest = DigestSettings(**(raw.get("digest") or {}))
    if digest.enabled and digest.section not in section_ids:
        raise ValueError(f"digest has unknown section {digest.section!r}")
    if not 0 <= digest.weekday <= 6:
        raise ValueError("digest weekday must be 0 (Monday) to 6 (Sunday)")

    return Config(
        settings=settings,
        edition=EditionSettings(**(raw.get("edition") or {})),
        summaries=SummarySettings(**(raw.get("summaries") or {})),
        topics=topics,
        sections=sections,
        sources=sources,
        reader=ReaderSettings(**(raw.get("reader") or {})),
        digest=digest,
        audio=AudioSettings(**(raw.get("audio") or {})),
    )
