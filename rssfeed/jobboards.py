"""Fetch opportunity postings: company job boards, listing pages and watched program pages.

Company job boards are found automatically: for each company we try its
likely names on the common hiring platforms (Greenhouse, Lever, Ashby,
Workable, Recruitee, SmartRecruiters, Personio, Breezy) and remember the
first one that answers with jobs.
"""

from __future__ import annotations

import hashlib
import logging
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests

from .config import Settings
from .process import clean_text

log = logging.getLogger(__name__)

PLATFORMS = ["greenhouse", "lever", "ashby", "workable", "recruitee", "smartrecruiters", "personio", "breezy"]


def _get(url: str, settings: Settings, **kwargs) -> requests.Response:
    resp = requests.get(
        url, timeout=settings.request_timeout,
        headers={"User-Agent": settings.user_agent, "Accept": "application/json, text/html;q=0.9, */*;q=0.8"},
        **kwargs,
    )
    resp.raise_for_status()
    return resp


# --- company job boards -------------------------------------------------------

def _greenhouse(slug: str, settings: Settings) -> list[dict]:
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", settings).json()
    return [{
        "title": j.get("title", ""),
        "link": j.get("absolute_url", ""),
        "location": (j.get("location") or {}).get("name", ""),
        "text": clean_text(clean_text(j.get("content", ""))),  # content is HTML-escaped HTML
    } for j in data["jobs"]]


def _lever(slug: str, settings: Settings) -> list[dict]:
    data = _get(f"https://api.lever.co/v0/postings/{slug}?mode=json", settings).json()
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


ADAPTERS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby, "workable": _workable,
            "recruitee": _recruitee, "smartrecruiters": _smartrecruiters, "personio": _personio, "breezy": _breezy}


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


def fetch_company(name: str, slugs: list[str], known: str | None, settings: Settings) -> tuple[list[dict], str]:
    """Jobs for one company and the "platform:slug" that served them.

    Tries the remembered board first, then every platform/slug combination.
    Raises BoardUnavailable if the remembered board has a temporary problem (or lists no
    jobs and no other board does), and LookupError if nothing answers with at least one job.
    """
    candidates = [known] if known else []
    candidates += [f"{p}:{s}" for s in slugs for p in PLATFORMS if f"{p}:{s}" != known]
    empty_known = False
    for board in candidates:
        platform, slug = board.split(":", 1)
        try:
            jobs = [j for j in ADAPTERS[platform](slug, settings) if j["title"] and j["link"]]
        except Exception as exc:
            if board == known and is_temporary(exc):
                raise BoardUnavailable(f"{board} temporarily unavailable ({exc})") from exc
            continue
        if jobs:
            log.info("%-40s %3d jobs (%s)", name, len(jobs), board)
            return jobs, board
        empty_known = empty_known or board == known
    if empty_known:
        # The board still answers but lists nothing today: keep it (and the postings we
        # know of) rather than forgetting it for a week.
        raise BoardUnavailable(f"{known} listed no jobs today")
    raise LookupError(f"no job board found (tried {len(candidates)} platform/name combinations)")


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
