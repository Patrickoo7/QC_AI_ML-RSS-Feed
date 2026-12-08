"""Fetch opportunity postings: company job boards, listing pages and watched program pages.

Each company's job board is set in opportunities.yaml as "platform:name" (e.g.
"greenhouse:riverlane"). When a board stops answering, or none is set, it is
found again from the company's careers page (whose links show which hiring
platform it uses), or by trying the company's likely names on every supported
platform: Greenhouse, Lever (US and EU), Ashby, Workable, Recruitee,
SmartRecruiters, Personio, Breezy, Teamtailor, Pinpoint and HiBob. A "page:"
board reads job links straight from a company's own careers page.
"""

from __future__ import annotations

import hashlib
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests

from .config import Settings
from .process import clean_text

log = logging.getLogger(__name__)

PLATFORMS = ["greenhouse", "lever", "lever-eu", "ashby", "workable", "recruitee", "smartrecruiters", "personio",
             "breezy", "teamtailor", "pinpoint", "hibob"]


def _get(url: str, settings: Settings, headers: dict | None = None, **kwargs) -> requests.Response:
    resp = requests.get(
        url, timeout=settings.request_timeout,
        headers={"User-Agent": settings.user_agent, "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
                 **(headers or {})},
        **kwargs,
    )
    resp.raise_for_status()
    return resp


def _host(slug: str, domain: str) -> str:
    """A platform name ("iqm" -> iqm.teamtailor.com) or a company's own domain for it (careers.pasqal.com)."""
    return slug if "." in slug else f"{slug}.{domain}"


# --- company job boards -------------------------------------------------------

def _greenhouse(slug: str, settings: Settings) -> list[dict]:
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", settings).json()
    return [{
        "title": j.get("title", ""),
        "link": j.get("absolute_url", ""),
        "location": (j.get("location") or {}).get("name", ""),
        "text": clean_text(clean_text(j.get("content", ""))),  # content is HTML-escaped HTML
    } for j in data["jobs"]]


def _lever(slug: str, settings: Settings, api: str = "api.lever.co") -> list[dict]:
    data = _get(f"https://{api}/v0/postings/{slug}?mode=json", settings).json()
    if not isinstance(data, list):
        raise ValueError("unexpected Lever response")
    return [{
        "title": j.get("text", ""),
        "link": j.get("hostedUrl", ""),
        "location": (j.get("categories") or {}).get("location", ""),
        "remote": j.get("workplaceType") == "remote",
        "text": j.get("descriptionPlain", "") + " " + clean_text(j.get("additionalPlain", "") or ""),
    } for j in data]


def _ashby(slug: str, settings: Settings) -> list[dict]:
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", settings).json()
    return [{
        "title": j.get("title", ""),
        "link": j.get("jobUrl", ""),
        "location": j.get("location", ""),
        "remote": bool(j.get("isRemote")),
        "text": j.get("descriptionPlain", "") + " " + str((j.get("compensation") or {}).get("compensationTierSummary") or ""),
    } for j in data["jobs"]]


def _workable(slug: str, settings: Settings) -> list[dict]:
    data = _get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}", settings).json()
    return [{
        "title": j.get("title", ""),
        "link": j.get("url") or j.get("shortlink", ""),
        "location": ", ".join(filter(None, [j.get("city"), j.get("country")])),
        "remote": bool(j.get("telecommuting")),
        "text": clean_text(j.get("description", "") or ""),
    } for j in data["jobs"]]


def _recruitee(slug: str, settings: Settings) -> list[dict]:
    data = _get(f"https://{slug}.recruitee.com/api/offers/", settings).json()
    return [{
        "title": j.get("title", ""),
        "link": j.get("careers_url", ""),
        "location": ", ".join(filter(None, [j.get("city"), j.get("country")])),
        "remote": bool(j.get("remote")),
        "text": clean_text(j.get("description", "") or "") + " " + clean_text(j.get("requirements", "") or ""),
    } for j in data["offers"]]


def _smartrecruiters(slug: str, settings: Settings) -> list[dict]:
    data = _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", settings).json()
    out = []
    for j in data["content"]:
        loc = j.get("location") or {}
        out.append({
            "title": j.get("name", ""),
            "link": f"https://jobs.smartrecruiters.com/{slug}/{j.get('id', '')}",
            "location": ", ".join(filter(None, [loc.get("city"), loc.get("country", "").upper()])),
            "remote": bool(loc.get("remote")),
            "text": "",
        })
    return out


def _personio(slug: str, settings: Settings) -> list[dict]:
    root = ET.fromstring(_get(f"https://{slug}.jobs.personio.de/xml", settings).content)
    out = []
    for pos in root.iter("position"):
        description = " ".join(clean_text(v.text or "") for v in pos.iter("value"))
        out.append({
            "title": pos.findtext("name", ""),
            "link": f"https://{slug}.jobs.personio.de/job/{pos.findtext('id', '')}",
            "location": pos.findtext("office", ""),
            "text": description,
        })
    return out


def _breezy(slug: str, settings: Settings) -> list[dict]:
    data = _get(f"https://{slug}.breezy.hr/json", settings).json()
    if not isinstance(data, list):
        raise ValueError("unexpected Breezy response")
    return [{
        "title": j.get("name", ""),
        "link": j.get("url", ""),
        "location": (j.get("location") or {}).get("name", ""),
        "remote": bool((j.get("location") or {}).get("is_remote")),
        "text": "",
    } for j in data]


def _lever_eu(slug: str, settings: Settings) -> list[dict]:
    return _lever(slug, settings, api="api.eu.lever.co")


TT = "{https://teamtailor.com/locations}"


def _teamtailor(slug: str, settings: Settings) -> list[dict]:
    root = ET.fromstring(_get(f"https://{_host(slug, 'teamtailor.com')}/jobs.rss", settings).content)
    out = []
    for item in root.iter("item"):
        places = [", ".join(filter(None, [loc.findtext(f"{TT}city", ""), loc.findtext(f"{TT}country", "")]))
                  for loc in item.iter(f"{TT}location")]
        out.append({
            "title": item.findtext("title", "").strip(),
            "link": item.findtext("link", "").strip(),
            "location": "; ".join(filter(None, places)),
            "remote": item.findtext("remoteStatus", "none") in ("fully", "remote"),
            "text": clean_text(item.findtext("description", "")),
        })
    return out


def _pinpoint(slug: str, settings: Settings) -> list[dict]:
    data = _get(f"https://{_host(slug, 'pinpointhq.com')}/postings.json", settings).json()
    out = []
    for j in data["data"]:
        text = " ".join(clean_text(j.get(k) or "") for k in ("description", "key_responsibilities",
                                                             "skills_knowledge_expertise", "benefits"))
        if j.get("compensation_visible") and j.get("compensation"):
            text += f" Compensation: {j['compensation']}."
        if j.get("deadline_at"):
            deadline = datetime.fromisoformat(str(j["deadline_at"]).replace("Z", "+00:00"))
            text += f" Application deadline: {deadline.day} {deadline:%B %Y}."
        out.append({
            "title": j.get("title", ""),
            "link": j.get("url", ""),
            "location": (j.get("location") or {}).get("name", ""),
            "remote": j.get("workplace_type") == "remote",
            "text": text,
        })
    return out


def _hibob(slug: str, settings: Settings) -> list[dict]:
    host = _host(slug, "careers.hibob.com")
    company = host.split(".", 1)[0]
    data = _get(f"https://{host}/api/job-ad", settings, headers={"companyidentifier": company}).json()
    return [{
        "title": j.get("title", ""),
        "link": f"https://{host}/jobs/{j.get('id', '')}",
        "location": ", ".join(filter(None, [j.get("site"), j.get("country")])),
        "remote": j.get("workspaceTypeId") == "remote",
        "text": " ".join(clean_text(j.get(k) or "") for k in ("description", "responsibilities", "requirements")),
    } for j in data["jobAdDetails"]]


def _page(slug: str, settings: Settings) -> list[dict]:
    """Job links on a company's own careers page: "page:URL" or "page:URL|part-of-job-links"."""
    url, _, contains = slug.partition("|")
    return [j for j in fetch_board(url, settings, contains) if j["link"].rstrip("/") != url.rstrip("/")]


ADAPTERS = {"greenhouse": _greenhouse, "lever": _lever, "lever-eu": _lever_eu, "ashby": _ashby,
            "workable": _workable, "recruitee": _recruitee, "smartrecruiters": _smartrecruiters,
            "personio": _personio, "breezy": _breezy, "teamtailor": _teamtailor, "pinpoint": _pinpoint,
            "hibob": _hibob, "page": _page}


# Links on a careers page that show which hiring platform (and which name on it) a company uses.
_BOARD_LINKS = [
    ("greenhouse", r"boards(?:-api)?(?:\.eu)?\.greenhouse\.io/(?:v1/boards/|embed/job_board(?:/js)?\?for=)?([\w-]+)"),
    ("greenhouse", r"job-boards(?:\.eu)?\.greenhouse\.io/([\w-]+)"),
    ("lever-eu", r"(?:jobs|api)\.eu\.lever\.co/(?:v0/postings/)?([\w-]+)"),
    ("lever", r"(?<!\.eu\.)(?:jobs|api)\.lever\.co/(?:v0/postings/)?([\w-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([\w.-]+)"),
    ("workable", r"apply\.workable\.com/([\w-]+)"),
    ("recruitee", r"([\w-]+)\.recruitee\.com"),
    ("smartrecruiters", r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)"),
    ("personio", r"([\w-]+)\.jobs\.personio\.(?:de|com)"),
    ("breezy", r"([\w-]+)\.breezy\.hr"),
    ("teamtailor", r"([\w-]+)\.teamtailor\.com"),
    ("pinpoint", r"([\w-]+)\.pinpointhq\.com"),
    ("hibob", r"([\w-]+)\.careers\.hibob\.com"),
]
_NOT_A_NAME = {"www", "api", "app", "assets", "cdn", "static", "embed", "js", "v0", "v1", "careers", "jobs", "images",
               "res", "help", "support", "my"}


def detect_boards(html: str, page_url: str = "") -> list[str]:
    """"platform:name" boards that a careers page links to, most frequent first."""
    counts: dict[str, int] = {}
    for platform, pattern in _BOARD_LINKS:
        for m in re.finditer(pattern, html, re.IGNORECASE):
            name = m.group(1).lower()
            if name not in _NOT_A_NAME:
                counts[f"{platform}:{name}"] = counts.get(f"{platform}:{name}", 0) + 1
    # Career sites on the company's own domain, run by Teamtailor or Pinpoint.
    host = urlsplit(page_url).hostname or ""
    if host and "teamtailor-cdn.com" in html:
        counts.setdefault(f"teamtailor:{host}", 1)
    if host and "pinpointhq" in html:
        counts.setdefault(f"pinpoint:{host}", 1)
    return sorted(counts, key=lambda b: -counts[b])


class BoardUnavailable(RuntimeError):
    """The remembered board had a bad day (timeout, rate limit, server error, or no jobs listed).

    The board is kept and tried again on the next run; it is not searched for again.
    """


def is_temporary(exc: Exception) -> bool:
    """A timeout, connection problem, rate limit or server error: worth trying again later."""
    if isinstance(exc, (requests.Timeout, requests.ConnectionError)):
        return True
    response = getattr(exc, "response", None)
    return isinstance(exc, requests.HTTPError) and response is not None and (
        response.status_code == 429 or response.status_code >= 500)


def fetch_company(name: str, slugs: list[str], known: str | None, settings: Settings,
                  configured: str = "", careers: str = "") -> tuple[list[dict], str]:
    """Jobs for one company and the "platform:name" board that served them.

    Tries the configured board (or else the remembered one) first, then boards linked from
    the careers page, then every platform with each of the company's likely names.
    Raises BoardUnavailable if that first board has a temporary problem (or lists no jobs
    and nothing else does), and LookupError if no board answers with jobs. A configured
    board that lists no jobs is a valid answer (the company isn't hiring).
    """
    first = configured or known or ""

    def candidates():
        if first:
            yield first
        if careers:
            try:
                page = _get(careers, settings)
                yield from detect_boards(page.text, page.url or careers)
            except Exception as exc:
                log.info("%-40s careers page unavailable (%s)", name, exc)
        for s in slugs:
            for p in PLATFORMS:
                yield f"{p}:{s}"

    tried: set[str] = set()
    empty_first = False
    for board in candidates():
        if board in tried:
            continue
        tried.add(board)
        platform, slug = board.split(":", 1)
        try:
            jobs = [j for j in ADAPTERS[platform](slug, settings) if j["title"] and j["link"]]
        except Exception as exc:
            if board == first and is_temporary(exc):
                raise BoardUnavailable(f"{board} temporarily unavailable ({exc})") from exc
            continue
        if jobs or (board == configured):
            if first and board != first:
                log.warning("%-40s board moved: %s no longer answers, using %s (update opportunities.yaml)",
                            name, first, board)
            log.info("%-40s %3d jobs (%s)", name, len(jobs), board)
            return jobs, board
        empty_first = empty_first or board == first
    if empty_first:
        # The board still answers but lists nothing today: keep it (and the postings we
        # know of) rather than forgetting it for a week.
        raise BoardUnavailable(f"{first} listed no jobs today")
    raise LookupError(f"no job board found (tried {len(tried)} boards)")


# --- listing pages and watched pages -------------------------------------------

class _PageParser(HTMLParser):
    """Collects links (href + text) and visible text, skipping scripts/styles/nav chrome."""

    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.text: list[str] = []
        self._skip = 0
        self._href: str | None = None
        self._anchor: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "a":
            self._href = dict(attrs).get("href")
            self._anchor = []

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(self._anchor)))
            self._href = None

    def handle_data(self, data):
        if self._skip:
            return
        self.text.append(data)
        if self._href is not None:
            self._anchor.append(data)


def parse_page(html: str) -> _PageParser:
    parser = _PageParser()
    parser.feed(html)
    return parser


def extract_links(html: str, base_url: str, href_contains: str = "", min_chars: int = 12) -> list[dict]:
    """Postings on a listing page: links whose text looks like a title."""
    seen, out = set(), []
    for href, text in parse_page(html).links:
        title = re.sub(r"\s+", " ", text).strip()
        if not href or len(title) < min_chars or href.startswith(("#", "mailto:", "javascript:")):
            continue
        link = urljoin(base_url, href)
        if href_contains and href_contains not in link:
            continue
        if link in seen:
            continue
        seen.add(link)
        out.append({"title": title, "link": link, "text": ""})
    return out


def fetch_board(url: str, settings: Settings, href_contains: str = "") -> list[dict]:
    return extract_links(_get(url, settings).text, url, href_contains)


_SIGNAL_RE = re.compile(r"deadline|appl(y|ication)|open|clos|call|submit|registration|20\d\d", re.IGNORECASE)


def page_fingerprint(html: str) -> tuple[str, str]:
    """(fingerprint, text) of a program page.

    Only lines that talk about applications, deadlines or years go into the
    fingerprint, so rotating banners and session tokens don't count as a change.
    """
    text = re.sub(r"[ \t]+", " ", "\n".join(parse_page(html).text))
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    signal = "\n".join(line for line in lines if _SIGNAL_RE.search(line))
    return hashlib.sha1(signal.encode("utf-8")).hexdigest(), " ".join(lines)


def fetch_watch(url: str, settings: Settings) -> tuple[str, str]:
    return page_fingerprint(_get(url, settings).text)
