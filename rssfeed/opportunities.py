"""QEC opportunities: PhD places, internships, jobs, events and grants.

Postings come from company job boards, listing pages, watched program pages
and opportunity-like items in the daily news. Each run they are classified,
merged into the tracker (state/opportunities.json) and expired once their
deadline passes or they disappear from their board.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

import yaml

from .config import Config, Keywords, Section
from .jobboards import BoardUnavailable, fetch_board, fetch_company, fetch_watch
from .models import Item
from .process import normalize_link, title_key, truncate
from .summarize import NoProviderAvailable

log = logging.getLogger(__name__)

TYPES = {
    "phd": "PhD",
    "internship": "Internship",
    "academic": "Academic",
    "job": "Job",
    "event": "Event",
    "grant": "Grant / challenge",
    "program": "Program",
}

# Checked in this order; the first match decides the type.
TYPE_KEYWORDS = [
    ("event", ["conference", "workshop", "summer school", "winter school", "school on", "symposium",
               "call for papers", "call for abstracts", "call for talks", "CFP", "seminar series", "hackathon"]),
    ("grant", ["grant", "microgrant", "funding call", "call for proposals", "prize", "challenge", "award",
               "scholarship"]),
    # Internship before PhD: "PhD Research Internship" is an internship for PhD students.
    ("internship", ["intern", "internship", "summer research", "visiting student", "student researcher",
                    "research student", "working student", "werkstudent", "master thesis", "master's thesis",
                    "industrial placement"]),
    ("phd", ["PhD", "Ph.D", "doctoral", "doctorate", "doctoral candidate", "promovendus"]),
    ("academic", ["postdoc", "post-doc", "post doc", "postdoctoral", "research fellow", "research associate", "faculty",
                  "professor", "lecturer", "tenure"]),
]

# Roles worth keeping from company job boards even without QEC keywords.
ROLE_KEYWORDS = Keywords(["intern", "internship", "PhD", "student", "research scientist", "scientist", "theorist",
                          "theory", "decoder", "decoding", "quantum software", "quantum algorithm", "algorithms",
                          "researcher", "fellow", "fault tolerance", "fault-tolerant", "physicist", "postdoc",
                          "postdoctoral"])

# Titles that are never research roles, whatever else they mention.
NON_RESEARCH = Keywords(["marketing", "sales", "finance", "financial", "accounting", "accountant", "procurement",
                         "supply chain", "purchasing", "acheteur", "buyer", "recruiter", "recruiting", "talent",
                         "HR", "human resources", "people partner", "office", "workplace", "legal", "counsel",
                         "compliance", "export control", "business development", "partnership", "partnerships",
                         "community manager", "communication", "communications", "technician", "operations",
                         "project manager", "programme manager", "program manager", "product manager",
                         "resume submission", "executive", "assistant", "administrative", "facilities",
                         "security", "veiligheidskundige", "secretary", "receptionist", "logistics"])

# Kinds of internship that count as research internships for the "For me" tab.
RESEARCH_INTERNSHIP = Keywords(["research", "researcher", "quantum", "error correction", "QEC", "algorithm",
                                "algorithms", "theory", "theoretical", "physics", "physicist", "compilation",
                                "architecture", "decoder", "decoding", "resource estimation", "simulation", "PhD"])

# What makes a PhD "close to QEC" for the target-country rule.
QC_CLOSE = Keywords(["quantum computing", "quantum computer", "quantum computation", "qubit", "quantum information",
                     "quantum error", "error correction", "fault-tolerant", "fault tolerance", "quantum algorithm",
                     "quantum software", "quantum control", "quantum network", "quantum networks", "quantum circuit",
                     "quantum hardware", "quantum architecture", "superconducting", "spin qubit", "trapped ion",
                     "neutral atom", "photonic quantum", "quantum codes", "decoder", "QEC"])

# News titles that announce an open opportunity (not just a company receiving a grant).
OPPORTUNITY_NEWS = Keywords(["PhD position", "PhD positions", "PhD student", "PhD students", "doctoral",
                             "internship", "fellowship", "call for", "applications open", "now accepting",
                             "apply", "summer school", "winter school", "scholarship", "vacancy", "vacancies",
                             "job opening", "hiring", "recruiting", "microgrant"])

PAID = re.compile(r"stipend|salary|salaries|fully[- ]funded|funded position|allowance|paid internship|"
                  r"compensation|remuneration|\bCHF\b|€|\$\d|£\d|¥|per month|per annum|TV-L|E13", re.IGNORECASE)
UNPAID = re.compile(r"\bunpaid\b|\bno stipend\b|\bvolunteer\b", re.IGNORECASE)
REMOTE = re.compile(r"\bremote\b|\bwork from home\b|\banywhere\b", re.IGNORECASE)

COUNTRIES = {
    "Netherlands": ["netherlands", "holland", "delft", "amsterdam", "leiden", "eindhoven", "utrecht", "twente",
                    "enschede", "groningen", "nijmegen", "rotterdam", "qutech"],
    "Switzerland": ["switzerland", "zurich", "zürich", "geneva", "genève", "lausanne", "epfl", "eth ", "basel",
                    "bern", "villigen", "psi "],
    "Germany": ["germany", "munich", "münchen", "garching", "berlin", "aachen", "jülich", "julich", "stuttgart",
                "karlsruhe", "dresden", "hamburg", "heidelberg", "mainz", "erlangen", "ulm", "saarbrücken",
                "darmstadt", "freiburg", "hannover", "tübingen"],
    "Belgium": ["belgium", "leuven", "brussels", "ghent", "antwerp", "imec"],
    "Luxembourg": ["luxembourg"],
    "Austria": ["austria", "vienna", "wien", "innsbruck", "graz", "linz", "klosterneuburg", "ista "],
    "France": ["france", "paris", "saclay", "grenoble", "lyon", "toulouse", "bordeaux", "inria", "sorbonne"],
    "Denmark": ["denmark", "copenhagen", "københavn", "aarhus", "lyngby", "niels bohr"],
    "United States": ["united states", "usa", "u.s.", "boston", "cambridge, ma", "new york", "california",
                      "palo alto", "berkeley", "san francisco", "seattle", "chicago", "maryland", "colorado",
                      "boulder", "broomfield", "pasadena", "new haven", "princeton", "texas", "massachusetts"],
    "United Kingdom": ["united kingdom", " uk", "england", "scotland", "london", "oxford", "cambridge", "bristol",
                       "edinburgh", "glasgow", "manchester", "sheffield", "riverlane"],
    "Ireland": ["ireland", "dublin"],
    "Spain": ["spain", "barcelona", "madrid", "icfo", "castelldefels"],
    "Italy": ["italy", "milan", "rome", "turin", "padua", "trento", "florence"],
    "Sweden": ["sweden", "stockholm", "gothenburg", "chalmers"],
    "Finland": ["finland", "helsinki", "espoo", "aalto"],
    "Norway": ["norway", "oslo", "trondheim"],
    "Poland": ["poland", "warsaw", "gdańsk", "gdansk", "kraków"],
    "Israel": ["israel", "tel aviv", "jerusalem", "haifa", "rehovot"],
    "Canada": ["canada", "waterloo", "toronto", "montreal", "montréal", "vancouver", "sherbrooke", "ottawa"],
    "Australia": ["australia", "sydney", "melbourne", "brisbane", "canberra"],
    "Japan": ["japan", "tokyo", "okinawa", "oist", "kyoto", "osaka", "riken"],
    "Singapore": ["singapore"],
    "India": ["india", "bangalore", "bengaluru", "pune", "mumbai", "delhi", "hyderabad", "chennai", "iisc", "iit "],
    "China": ["china", "beijing", "shanghai", "hefei", "shenzhen"],
}

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], start=1)}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})
_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DATE_PATTERNS = [
    (re.compile(rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}\.?,?\s+(\d{{4}})", re.I), "dmy"),
    (re.compile(rf"{_MON}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})", re.I), "mdy"),
    (re.compile(r"(\d{4})-(\d{2})-(\d{2})"), "iso"),
    (re.compile(r"(\d{1,2})[./](\d{1,2})[./](\d{4})"), "dmy_num"),
]
_DEADLINE_CUE = re.compile(r"deadline|apply by|apply before|closing date|closes on|applications? (?:close|due)|"
                           r"due date|submission|no later than|until", re.I)


@dataclass
class Opportunity:
    id: str
    title: str
    link: str
    source: str
    type: str
    first_seen: str
    last_seen: str
    qec: bool = False
    country: str = ""
    remote: bool = False
    paid: bool = False
    deadline: str = ""          # YYYY-MM-DD, or "" when unknown
    summary: str = ""
    eligibility: str = ""
    stipend: str = ""
    program: bool = False       # a recurring program from the watchlist
    updated: str = ""           # date a watched program page last changed
    window: str = ""            # human description of the usual application window
    announced: str = ""         # date of the daily edition that first listed it
    ai: bool = False            # summary/eligibility came from the AI model
    text: str = field(default="", repr=False)   # not stored

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("text")
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Opportunity:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class OpportunityConfig:
    target_start: str = "2028-01"
    target_countries: list[str] = field(default_factory=list)
    expiry_days: int = 60
    max_in_edition: int = 8
    boards: list[dict] = field(default_factory=list)
    companies: list[dict] = field(default_factory=list)
    watch: list[dict] = field(default_factory=list)


def load_opportunity_config(path: str | Path) -> OpportunityConfig | None:
    path = Path(path)
    if not path.exists():
        return None
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    cfg = OpportunityConfig(**(raw.get("settings") or {}))
    cfg.target_start = str(cfg.target_start)
    cfg.boards = raw.get("boards") or []
    cfg.companies = raw.get("companies") or []
    cfg.watch = raw.get("watch") or []
    return cfg


# --- detection -----------------------------------------------------------------

_TYPE_MATCHERS = [(t, Keywords(words)) for t, words in TYPE_KEYWORDS]


def detect_type(title: str, text: str = "") -> str:
    """From the title only: job ads mention "PhD" in their requirements all the time."""
    for t, kw in _TYPE_MATCHERS:
        if kw.matches(title):
            return t
    return "job"


_LEADING_DATE = re.compile(rf"^(?:{_MON}\.?\s+\d{{1,2}},?\s+\d{{4}}|\d{{1,2}}\s+{_MON}\.?\s+\d{{4}})\s*[-–:|]?\s*", re.I)


_COUNTRY_RES = [(country, re.compile(r"(?<!\w)(?:" + "|".join(re.escape(n.strip()) for n in needles) + r")(?!\w)"))
                for country, needles in COUNTRIES.items()]


def detect_country(*texts: str) -> str:
    for text in texts:
        low = text.lower()
        for country, pattern in _COUNTRY_RES:
            if pattern.search(low):
                return country
    return ""


def _to_date(match: re.Match, kind: str) -> date | None:
    g = match.groups()
    try:
        if kind == "dmy":
            return date(int(g[2]), MONTHS[g[1][:3].lower()], int(g[0]))
        if kind == "mdy":
            return date(int(g[2]), MONTHS[g[0][:3].lower()], int(g[1]))
        if kind == "iso":
            return date(int(g[0]), int(g[1]), int(g[2]))
        return date(int(g[2]), int(g[1]), int(g[0]))
    except (ValueError, KeyError):
        return None


def detect_deadline(text: str, today: date) -> str:
    """The first plausible future date that follows a deadline cue."""
    for cue in _DEADLINE_CUE.finditer(text):
        window = text[cue.end(): cue.end() + 60]
        for pattern, kind in _DATE_PATTERNS:
            m = pattern.search(window)
            if m:
                d = _to_date(m, kind)
                if d and today <= d <= today + timedelta(days=730):
                    return d.isoformat()
    return ""


def next_window(deadlines: list[str], today: date) -> str:
    """Next occurrence of yearly deadlines given as MM-DD."""
    upcoming = []
    for md in deadlines:
        month, day = (int(x) for x in str(md).split("-"))
        for year in (today.year, today.year + 1):
            try:
                d = date(year, month, day)
            except ValueError:
                continue
            if d >= today:
                upcoming.append(d)
                break
    return min(upcoming).isoformat() if upcoming else ""


def is_qec(qec: Section, title: str, text: str) -> bool:
    return qec.matches(title, text)


def build(title: str, link: str, source: str, text: str, today: str, config: Config, opp: OpportunityConfig,
          location: str = "", remote: bool = False, kind: str = "", country: str = "",
          qec_from_text: bool = True) -> Opportunity | None:
    """One opportunity, or None if it's unpaid.

    qec_from_text=False judges QEC relevance on the title alone: company job ads
    carry boilerplate about the company's error-corrected qubits.
    """
    title = _LEADING_DATE.sub("", re.sub(r"\s+", " ", title).strip())  # some boards prefix the posting date
    if UNPAID.search(f"{title} {text}"):
        return None
    return Opportunity(
        id=normalize_link(link),
        title=title,
        link=link,
        source=source,
        type=kind or detect_type(title, text),
        first_seen=today,
        last_seen=today,
        qec=is_qec(config.section("qec"), title, text if qec_from_text else ""),
        country=detect_country(location, title) or country or detect_country(text),
        remote=remote or bool(REMOTE.search(location)),
        paid=bool(PAID.search(f"{title} {text}")),
        deadline=detect_deadline(text, date.fromisoformat(today)),
        summary=truncate(text, 280) if text else "",
        text=text,
    )


def for_me(o: Opportunity, target_countries) -> str:
    """Why an opportunity is relevant to the user, or "" if it isn't.

    PhDs: QEC anywhere, or close-to-QEC in a target country. Research internships
    anywhere. QEC roles and events. Everything on the curated watchlist.
    """
    if o.program:
        return "On your watchlist"
    if o.type == "phd":
        if o.qec:
            return "QEC PhD"
        if o.country in set(target_countries) and QC_CLOSE.matches(o.title):
            return f"PhD in {o.country}"
        return ""
    if o.type == "internship":
        return "Research internship" if RESEARCH_INTERNSHIP.matches(o.title) else ""
    if o.qec and o.type in ("job", "event", "grant"):
        return {"job": "QEC role", "event": "QEC event", "grant": "QEC grant"}[o.type]
    return ""


# --- collection ---------------------------------------------------------------

NO_BOARD_RECHECK_DAYS = 7


@dataclass
class SourceStatus:
    name: str
    kind: str
    url: str
    entries: int = 0
    error: str | None = None
    board: str = ""


def _quantum(config: Config, title: str, text: str) -> bool:
    return config.topics["quantum"].matches(f"{title} {text}")


def collect(config: Config, opp: OpportunityConfig, known_boards: dict[str, str], today: str,
            workers: int = 8) -> tuple[list[Opportunity], dict[str, str], list[SourceStatus], dict[str, tuple[str, str]]]:
    """Fetch every opportunity source.

    Returns (postings, boards found, per-source status, watched pages {url: (fingerprint, text)}).
    """
    settings = config.settings
    qec = config.section("qec")

    def company(c: dict):
        status = SourceStatus(c["name"], "company", c.get("careers", ""))
        configured = c.get("board", "")
        known = known_boards.get(c["name"])
        if known and known.startswith("none:"):
            # No board found recently: search all platforms again only once a week.
            checked = known.split(":", 1)[1]
            if not configured and (date.fromisoformat(today) - date.fromisoformat(checked)
                                   < timedelta(days=NO_BOARD_RECHECK_DAYS)):
                status.error = f"no supported job board (last searched {checked}, rechecked weekly)"
                return status, [], None
            known = None
        slugs = c.get("slugs") or ([] if configured else [c["name"].lower()])
        try:
            jobs, board = fetch_company(c["name"], slugs, known, settings, configured=configured,
                                        careers=c.get("careers", ""))
        except BoardUnavailable as exc:
            # Keep the remembered board; its stored postings stay because the source failed today.
            status.error, status.board = str(exc), known or ""
            log.warning("%-40s FAILED: %s (board kept)", c["name"], exc)
            return status, [], known
        except LookupError as exc:
            status.error = str(exc)
            log.warning("%-40s FAILED: %s", c["name"], exc)
            return status, [], f"none:{today}"
        except Exception as exc:
            status.error = str(exc)
            log.warning("%-40s FAILED: %s", c["name"], exc)
            return status, [], None
        status.board, status.entries = board, len(jobs)
        out = []
        for j in jobs:
            # Company boards list every role; keep QEC and research/student roles, judged on the title.
            if NON_RESEARCH.matches(j["title"]):
                continue
            if not (qec.matches(j["title"], "") or ROLE_KEYWORDS.matches(j["title"])):
                continue
            o = build(j["title"], j["link"], c["name"], j["text"], today, config, opp,
                      location=j.get("location") or c.get("location", ""), remote=j.get("remote", False),
                      qec_from_text=False)
            if o:
                o.title = f"{o.title} — {c['name']}"
                o.summary = ""  # job ads open with company boilerplate; the AI summary (if any) replaces this
                out.append(o)
        return status, out, board

    def board(b: dict):
        status = SourceStatus(b["name"], "board", b["url"])
        try:
            links = fetch_board(b["url"], settings, b.get("href_contains", ""))
        except Exception as exc:
            status.error = str(exc)
            log.warning("%-40s FAILED: %s", b["name"], exc)
            return status, [], None
        status.entries = len(links)
        out = []
        for j in links:
            # Listing pages: keep quantum-related postings (all of them on quantum-only boards).
            if not (b.get("all_quantum") or _quantum(config, j["title"], "")) or NON_RESEARCH.matches(j["title"]):
                continue
            o = build(j["title"], j["link"], b["name"], "", today, config, opp, kind=b.get("type", ""),
                      country=b.get("country", ""))
            if o:
                out.append(o)
        log.info("%-40s %3d links, %d kept", b["name"], len(links), len(out))
        return status, out, None

    def watch(w: dict):
        status = SourceStatus(w["name"], "watch", w["url"])
        try:
            fingerprint, text = fetch_watch(w["url"], settings)
        except Exception as exc:
            status.error = str(exc)
            log.warning("%-40s FAILED: %s", w["name"], exc)
            return status, [], None
        status.entries = 1
        return status, [], (w["url"], (fingerprint, text))

    jobs = [(company, c) for c in opp.companies] + [(board, b) for b in opp.boards] + [(watch, w) for w in opp.watch]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda job: job[0](job[1]), jobs))

    postings: list[Opportunity] = []
    boards: dict[str, str] = {}
    statuses: list[SourceStatus] = []
    pages: dict[str, tuple[str, str]] = {}
    for (fn, src), (status, items, extra) in zip(jobs, results):
        statuses.append(status)
        postings.extend(items)
        if fn is company and extra:
            boards[src["name"]] = extra
        if fn is watch and extra:
            pages[extra[0]] = extra[1]
    return postings, boards, statuses, pages


def from_news(items: list[Item], config: Config, opp: OpportunityConfig, today: str) -> list[Opportunity]:
    """Opportunity-like items in the daily news (e.g. "Riverlane opens QEC fellowship")."""
    out = []
    for item in items:
        if item.kind == "paper" or item.topic != "quantum":
            continue
        if not OPPORTUNITY_NEWS.matches(item.title):
            continue
        o = build(item.title, item.link, item.sources[0], item.text or item.excerpt, today, config, opp)
        if o:
            out.append(o)
    return out


def watched_programs(opp: OpportunityConfig, config: Config, today: str) -> list[Opportunity]:
    out = []
    for w in opp.watch:
        deadline = next_window(w.get("deadlines") or [], date.fromisoformat(today))
        out.append(Opportunity(
            id=normalize_link(w["url"]), title=w["name"], link=w["url"], source="Watchlist",
            type=w.get("type", "program"), first_seen=today, last_seen=today,
            qec=bool(w.get("qec")), country=w.get("country", ""), remote=bool(w.get("remote")),
            paid=bool(w.get("stipend")), deadline=deadline, summary=w.get("about", ""),
            eligibility=w.get("eligibility", ""), stipend=w.get("stipend", ""), program=True,
            window=w.get("window", ""),
        ))
    return out


# --- tracker ------------------------------------------------------------------

class Tracker:
    """Open opportunities, persisted in state/opportunities.json."""

    def __init__(self, data: dict | None = None):
        data = data or {}
        self.items: dict[str, Opportunity] = {k: Opportunity.from_dict(v) for k, v in (data.get("items") or {}).items()}
        self.boards: dict[str, str] = dict(data.get("boards") or {})
        self.pages: dict[str, dict] = dict(data.get("pages") or {})

    def to_dict(self) -> dict:
        return {"items": {k: v.to_dict() for k, v in self.items.items()}, "boards": self.boards, "pages": self.pages}

    def update(self, postings: list[Opportunity], programs: list[Opportunity], ok_sources: set[str],
               pages: dict[str, tuple[str, str]], opp: OpportunityConfig, today: str) -> None:
        # Merge postings, de-duplicating by link and by title.
        by_title = {title_key(o.title): k for k, o in self.items.items() if not o.program}
        for o in postings:
            key = o.id if o.id in self.items else by_title.get(title_key(o.title), o.id)
            existing = self.items.get(key)
            if existing:
                # Re-seen: take today's classification (rules may have improved), keep
                # what only an earlier run knew (an AI-found deadline or summary).
                existing.last_seen = today
                existing.title, existing.type, existing.qec = o.title, o.type, o.qec
                existing.country = o.country or existing.country
                existing.paid = o.paid or existing.paid
                existing.deadline = o.deadline or existing.deadline
                if not existing.ai:
                    existing.summary = o.summary
            else:
                self.items[o.id] = o
                by_title[title_key(o.title)] = o.id

        # Watched programs: refresh config fields, keep what earlier runs knew (when it was
        # first seen and first announced, AI notes), flag page changes.
        configured = set()
        for p in programs:
            configured.add(p.id)
            old = self.items.get(p.id)
            if old:
                p.first_seen, p.updated, p.announced = old.first_seen, old.updated, old.announced
                p.summary, p.ai = old.summary or p.summary, old.ai
            page = pages.get(p.link)
            if page:
                fingerprint = page[0]
                previous = self.pages.get(p.link, {}).get("fingerprint")
                if previous and previous != fingerprint:
                    p.updated = today
                self.pages[p.link] = {"fingerprint": fingerprint}
            self.items[p.id] = p

        # Drop what's gone: past deadlines, postings removed from a board that was
        # fetched fine today, stale undated items, and programs removed from the watchlist.
        cutoff = (date.fromisoformat(today) - timedelta(days=opp.expiry_days)).isoformat()
        for key, o in list(self.items.items()):
            if o.program:
                if key not in configured:
                    del self.items[key]
                continue
            gone = o.source in ok_sources and o.last_seen != today
            # Undated postings stay while their source keeps listing them; ones nobody has
            # re-listed for expiry_days (news items, boards that keep failing) drop off.
            expired = (o.deadline and o.deadline < today) or (not o.deadline and o.last_seen < cutoff)
            if gone or expired:
                del self.items[key]

    def prune(self, config: Config, opp: OpportunityConfig) -> int:
        """Drop stored items that today's rules would no longer collect."""
        sources = {c["name"] for c in opp.companies} | {b["name"] for b in opp.boards}
        news = {s.name for s in config.sources}
        companies = {c["name"] for c in opp.companies}

        def valid(o: Opportunity) -> bool:
            if o.program:
                return True
            title = o.title.rsplit(" — ", 1)[0] if o.source in companies else o.title
            if NON_RESEARCH.matches(title):
                return False
            if o.source in sources:
                return True
            return o.source in news and OPPORTUNITY_NEWS.matches(title)

        stale = [k for k, o in self.items.items() if not valid(o)]
        for k in stale:
            del self.items[k]
        return len(stale)

    def announce(self, day: str, target_countries: list[str]) -> list[Opportunity]:
        """Opportunities not yet in any edition (or whose program page changed since), marked as announced."""
        fresh = [o for o in self.items.values() if not o.announced or (o.updated and o.updated > o.announced)]
        for o in fresh:
            o.announced = day
        ranked = rank(fresh, target_countries)
        return [o for o in ranked if for_me(o, target_countries)] + [o for o in ranked if not for_me(o, target_countries)]

    def open_items(self, target_countries: list[str]) -> list[Opportunity]:
        return rank(list(self.items.values()), target_countries)


def rank(items: list[Opportunity], target_countries: list[str]) -> list[Opportunity]:
    """Deadline first (undated last); then QEC, target-country PhDs, paid."""
    targets = set(target_countries)

    def key(o: Opportunity):
        return (
            o.deadline or "9999",
            not o.qec,
            not (o.type == "phd" and o.country in targets),
            not o.paid,
            o.title.lower(),
        )
    return sorted(items, key=key)


def road_to_phd(target_start: str, today: date) -> dict:
    """Rough PhD timeline: European positions are usually advertised 3–9 months before they start."""
    year, month = (int(x) for x in target_start.split("-")[:2])
    start = date(year, month, 1)

    def shift(d: date, months: int) -> date:
        total = d.year * 12 + d.month - 1 + months
        return date(total // 12, total % 12 + 1, 1)

    window_open, window_close = shift(start, -9), shift(start, -3)
    months_to_open = (window_open.year - today.year) * 12 + window_open.month - today.month
    return {"start": start, "window_open": window_open, "window_close": window_close,
            "months_to_open": months_to_open}


# --- optional AI extraction ----------------------------------------------------

EXTRACT_PROMPT = """\
You help a student track quantum error correction opportunities. For each posting you get its id, \
title and text. Return JSON: {"items": [{"id": "<id>", "summary": "...", "deadline": "YYYY-MM-DD or null", \
"country": "... or null", "paid": true/false/null, "eligibility": "... or null"}]}
- summary: one plain-English sentence on what the opportunity is.
- deadline: the application deadline if the text states one, else null.
- paid: true if a salary, stipend or funding is mentioned, false if it says unpaid, else null.
- eligibility: who can apply, in a few words, if stated.
Use only facts in the text. Return every id exactly once."""


def enrich(items: list[Opportunity], providers, today: str, max_requests: int = 4) -> int:
    """Fill summary/deadline/country/paid/eligibility via the AI providers. Best effort."""
    todo = [o for o in items if o.text and not o.program][: max_requests * 5]
    done = 0
    for start in range(0, len(todo), 5):
        batch = todo[start: start + 5]
        payload = [{"id": str(n), "title": o.title, "text": truncate(o.text, 1500)} for n, o in enumerate(batch)]
        try:
            reply = providers.chat_json(EXTRACT_PROMPT, {"items": payload})
        except NoProviderAvailable as exc:
            log.warning("opportunities: extraction stopped, no provider left (%s)", exc)
            break
        except Exception as exc:
            log.warning("opportunities: extraction failed (%s)", exc)
            continue
        results = {str(r.get("id")): r for r in reply.get("items", []) if isinstance(r, dict)}
        for n, o in enumerate(batch):
            r = results.get(str(n))
            if not r:
                continue
            o.summary = str(r.get("summary") or o.summary).strip()
            d = str(r.get("deadline") or "")
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) and d >= today:
                o.deadline = d
            o.country = o.country or str(r.get("country") or "")
            if r.get("paid") is True:
                o.paid = True
            o.eligibility = str(r.get("eligibility") or "").strip()
            o.ai = True
            done += 1
    return done
