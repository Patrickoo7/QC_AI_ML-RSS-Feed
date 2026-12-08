"""Write the site: today's edition, the archive, the daily RSS feed, OPML and status."""

from __future__ import annotations

import json
import shutil
import xml.etree.ElementTree as ET
from datetime import date, datetime
from email.utils import format_datetime
from html import escape
from pathlib import Path

from .config import Config
from .curate import Edition
from .digest import Digest
from .fetch import FetchResult
from .models import Item
from .process import truncate
from .render_opps import build_opps_rss, render_edition_section, render_feed_section, render_for_me, render_tracker

ATOM_NS = "http://www.w3.org/2005/Atom"
ET.register_namespace("atom", ATOM_NS)

TEMPLATE = Path(__file__).with_name("template.html")
STATIC = Path(__file__).with_name("static")
KIND_LABELS = {"paper": "Paper", "news": "News", "blog": "Blog"}


def pretty_date(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d:%A}, {d.day} {d:%B %Y}"


def short_date(d: date | datetime) -> str:
    return f"{d.day} {d:%b}"  # strftime's %-d isn't portable to Windows


def pretty_range(start: str, end: str) -> str:
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    if (a.year, a.month) == (b.year, b.month):
        return f"{a.day}–{b.day} {b:%B %Y}"
    if a.year == b.year:
        return f"{a.day} {a:%B} – {b.day} {b:%B %Y}"
    return f"{a.day} {a:%B %Y} – {b.day} {b:%B %Y}"


def digest_heading(d: Digest) -> str:
    return f"{d.title}: {pretty_range(d.start, d.end)}"


def _links(item: Item) -> str:
    links = [f'<a href="{escape(item.link)}" target="_blank" rel="noopener">Original ↗</a>']
    if item.pdf_link:
        links.append(f'<a href="{escape(item.pdf_link)}" target="_blank" rel="noopener">PDF</a>')
    return " ".join(links)


def render_card(item: Item, config: Config, show_section: bool = False) -> str:
    badges = f'<span class="kind kind-{escape(item.kind)}">{KIND_LABELS.get(item.kind, item.kind)}</span>'
    if show_section and item.section:
        badges += f'<span class="sec">{escape(config.section(item.section).title)}</span>'
    if item.summary:
        body = f'<p class="summary">{escape(item.summary)}</p>'
        if item.why:
            body += f'<p class="why"><strong>Why it matters:</strong> {escape(item.why)}</p>'
    elif item.excerpt:
        body = f'<p class="summary original"><span class="label">Original summary</span> {escape(item.excerpt)}</p>'
    else:
        body = ""
    data = {"url": item.link, "title": item.title, "summary": item.summary, "why": item.why,
            "excerpt": item.excerpt, "source": ", ".join(item.sources)}
    attrs = " ".join(f'data-{k}="{escape(v)}"' for k, v in data.items() if v)
    return (
        f'<article class="card story" {attrs}><div class="badges">{badges}</div>'
        f'<h3><a href="{escape(item.link)}" target="_blank" rel="noopener">{escape(item.title)}</a></h3>'
        f"{body}"
        f'<div class="meta"><span>{escape(", ".join(item.sources))}</span>'
        f'<span>{short_date(item.published)}</span><span class="links">{_links(item)}</span></div>'
        '<div class="acts"><button class="btn" data-act="read">📖 Read here</button>'
        '<button class="btn" data-act="listen">🔊 Listen</button></div></article>'
    )


def render_row(item: Item, config: Config) -> str:
    """A compact story: title, one-line summary, links, and the read/listen buttons."""
    if item.brief:
        line = f'<p class="brief">{escape(item.brief)}</p>'
    elif item.excerpt:
        line = f'<p class="brief original">{escape(truncate(item.excerpt, 220))}</p>'
    else:
        line = ""
    data = {"url": item.link, "title": item.title, "summary": item.brief, "excerpt": item.excerpt,
            "source": ", ".join(item.sources)}
    attrs = " ".join(f'data-{k}="{escape(v)}"' for k, v in data.items() if v)
    return (
        f'<article class="story row" {attrs}>'
        f'<h4><a href="{escape(item.link)}" target="_blank" rel="noopener">{escape(item.title)}</a></h4>{line}'
        f'<div class="meta"><span>{KIND_LABELS.get(item.kind, item.kind)} · {escape(", ".join(item.sources))}</span>'
        f'<span>{short_date(item.published)}</span><span class="links">{_links(item)}'
        '<button class="btn small" data-act="read" aria-label="Read here">📖</button>'
        '<button class="btn small" data-act="listen" aria-label="Listen">🔊</button></span></div></article>'
    )


def listed(edition: Edition, section) -> list[Item]:
    """Items of a show_all section beyond its picks (shown as compact rows, not under "Everything else")."""
    return edition.more.get(section.id, []) if section.show_all else []


def render_edition(edition: Edition, config: Config, prev_day: str | None = None, next_day: str | None = None,
                   archive_prefix: str = "archive/", targets: frozenset[str] = frozenset(), root: str = "",
                   digest: Digest | None = None) -> str:
    parts = []
    toc = []
    if digest:
        parts.append(
            f'<a class="digest-card" href="{root}digest/{escape(digest.id)}.html"><strong>🗓️ {escape(digest.title)} is out</strong>'
            f'<span>{len(digest.items)} QEC papers and news items from {escape(pretty_range(digest.start, digest.end))}, '
            "grouped by theme, each with a one-line summary →</span></a>")
    opps = render_edition_section(edition, date.fromisoformat(edition.date), set(targets), root)
    if edition.top:
        toc.append('<a href="#top">Top picks</a>')
        cards = "".join(render_card(i, config, show_section=True) for i in edition.top)
        parts.append(f'<section id="top"><h2>Top {len(edition.top)} today</h2>{cards}</section>')
    for section in config.sections:
        items = edition.sections.get(section.id) or []
        rows = listed(edition, section)
        if not items and not rows:
            continue
        toc.append(f'<a href="#{escape(section.id)}">{escape(section.title)}</a>')
        cards = "".join(render_card(i, config) for i in items)
        if rows:
            heading = section.more_title or f"More in {section.title}"
            cards += (f'<div class="listed"><h3>{escape(heading)} ({len(rows)})</h3>'
                      + "".join(render_row(i, config) for i in rows) + "</div>")
        blurb = f'<p class="blurb">{escape(section.blurb)}</p>' if section.blurb else ""
        parts.append(f'<section id="{escape(section.id)}"><h2>{escape(section.title)}</h2>{blurb}{cards}</section>')
        if section.id == "qec" and opps:
            toc.append('<a href="#opportunities">QEC opportunities</a>')
            parts.append(opps)
            opps = ""
    if opps:  # no QEC picks today: show opportunities right after the top picks
        toc.insert(1 if edition.top else 0, '<a href="#opportunities">QEC opportunities</a>')
        parts.insert(1 if edition.top else 0, opps)

    more_count = sum(len(v) for v in edition.more.values())
    rest_count = sum(len(edition.more.get(sec.id, [])) for sec in config.sections if not sec.show_all)
    if rest_count:
        toc.append(f'<a href="#more">Everything else ({rest_count})</a>')
        groups = []
        for section in config.sections:
            items = edition.more.get(section.id)
            if not items or section.show_all:
                continue
            rows = "".join(
                f'<li><a href="{escape(i.link)}" target="_blank" rel="noopener">{escape(i.title)}</a>'
                f'<span class="src">{KIND_LABELS.get(i.kind, i.kind)} · {escape(", ".join(i.sources))}</span></li>'
                for i in items
            )
            groups.append(f"<details><summary>{escape(section.title)} ({len(items)})</summary><ul>{rows}</ul></details>")
        parts.append(f'<section id="more"><h2>Everything else today</h2>'
                     f'<p class="blurb">The rest of today\'s new items, titles and links only.</p>{"".join(groups)}</section>')

    if not parts:
        parts.append('<p class="empty">Nothing new since the last edition.</p>')

    picked = len(edition.picked())
    stats = f"{picked} picks · {more_count} more new items"
    if edition.hidden:
        stats += f" · {edition.hidden} lower-ranked items skipped"
    pager = []
    if prev_day:
        pager.append(f'<a href="{archive_prefix}{prev_day}.html">← {short_date(date.fromisoformat(prev_day))}</a>')
    if next_day:
        pager.append(f'<a href="{archive_prefix}{next_day}.html">{short_date(date.fromisoformat(next_day))} →</a>')
    head = (
        f'<div class="edition-head"><p class="date">{pretty_date(edition.date)}</p>'
        f'<p class="stats">{stats}</p>'
        + (f'<p class="pager">{" · ".join(pager)}</p>' if pager else "")
        + "</div>"
    )
    nav = f'<nav class="toc">{" ".join(toc)}</nav>' if toc else ""
    return head + nav + "".join(parts)


def render_archive(editions: list[Edition], digests=()) -> str:
    rows = "".join(
        f'<li><a href="archive/{e.date}.html">{pretty_date(e.date)}</a>'
        f'<span class="src">{len(e.picked())} picks · {sum(len(v) for v in e.more.values())} more</span></li>'
        for e in editions
    )
    weekly = ""
    if digests:
        weekly = "<h2>QEC digests</h2><ul class=\"archive\">" + "".join(
            f'<li><a href="digest/{escape(d.id)}.html">{escape(digest_heading(d))}</a>'
            f'<span class="src">{len(d.items)} items</span></li>' for d in digests) + "</ul><h2>Daily editions</h2>"
    return f'<div class="edition-head"><p class="date">Archive</p></div>{weekly}<ul class="archive">{rows}</ul>' if rows \
        else '<p class="empty">No editions yet.</p>'


def render_digest(d: Digest, config: Config) -> str:
    toc, parts = [], []
    for n, (name, items) in enumerate(d.groups, 1):
        toc.append(f'<a href="#theme-{n}">{escape(name)} ({len(items)})</a>')
        rows = "".join(render_row(i, config) for i in items)
        parts.append(f'<section id="theme-{n}"><h2>{escape(name)}</h2>{rows}</section>')
    head = (f'<div class="edition-head"><p class="date">{escape(digest_heading(d))}</p>'
            f'<p class="stats">{len(d.items)} quantum error correction papers and news items, grouped by theme</p></div>')
    overview = (f'<div class="overview"><p class="label-line">This week in brief</p><p>{escape(d.overview)}</p></div>'
                if d.overview else "")
    nav = f'<nav class="toc">{" ".join(toc)}</nav>' if toc else ""
    return head + overview + nav + ("".join(parts) or '<p class="empty">No QEC items in this period.</p>')


def render_digest_index(digests: list, config: Config) -> str:
    """qec-weekly.html: the latest digest in full, then the earlier ones."""
    if not digests:
        day = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][config.digest.weekday]
        return ('<div class="edition-head"><p class="date">' + escape(config.digest.title) + '</p></div>'
                f'<p class="empty">The first digest comes out on {day}.</p>')
    earlier = "".join(
        f'<li><a href="digest/{escape(d.id)}.html">{escape(digest_heading(d))}</a>'
        f'<span class="src">{len(d.items)} items</span></li>' for d in digests[1:])
    more = f'<section id="earlier"><h2>Earlier digests</h2><ul class="archive">{earlier}</ul></section>' if earlier else ""
    return render_digest(digests[0], config) + more


def render_digest_feed_html(d: Digest, config: Config) -> str:
    out = [f"<p>{escape(d.overview)}</p>"] if d.overview else []
    for name, items in d.groups:
        rows = "".join(f'<li><a href="{escape(i.link)}">{escape(i.title)}</a>'
                       + (f" — {escape(i.brief)}" if i.brief else "") + "</li>" for i in items)
        out.append(f"<h3>{escape(name)}</h3><ul>{rows}</ul>")
    return "".join(out) or "<p>No QEC items in this period.</p>"


def build_digest_rss(digests: list, config: Config, now: datetime) -> bytes:
    s = config.settings
    self_url = s.site_url + "qec-weekly.xml"
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = f"{s.title} — {config.digest.title}"
    ET.SubElement(channel, "link").text = s.site_url + "qec-weekly.html"
    ET.SubElement(channel, "description").text = "Every quantum error correction paper and news item of the week, grouped by theme."
    ET.SubElement(channel, "language").text = "en"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(now)
    ET.SubElement(channel, f"{{{ATOM_NS}}}link", href=self_url, rel="self", type="application/rss+xml")
    for d in digests[: config.digest.feed_digests]:
        url = f"{s.site_url}digest/{d.id}.html"
        el = ET.SubElement(channel, "item")
        ET.SubElement(el, "title").text = digest_heading(d)
        ET.SubElement(el, "link").text = url
        ET.SubElement(el, "guid", isPermaLink="true").text = url
        ET.SubElement(el, "pubDate").text = format_datetime(d.generated)
        ET.SubElement(el, "description").text = render_digest_feed_html(d, config)
    ET.indent(rss)
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


def player_config(config: Config, edition: Edition | None = None, latest: bool = False,
                  label: str = "", intro: str = "", root: str = "") -> str:
    """JSON for the page's reader/listen script (static/player.js).

    On the front page (`latest`), the script also warns when the newest edition is older
    than it should be, i.e. the daily run didn't publish today's.
    """
    s = config.settings
    data = {"reader": {"services": config.reader.services, "worker_url": config.reader.worker_url}}
    if edition:
        data["edition"] = {"date": pretty_date(edition.date), "iso": edition.date,
                           "opportunities": len(edition.opportunities)}
        if config.audio.enabled:
            # The recorded briefing, if one was made: audio/DATE.json (chapters) and .mp3.
            data["edition"]["audio"] = f"{root}audio/{edition.date}"
            data["podcast"] = f"{root}podcast.xml"
    if label:
        data["label"] = label            # the player bar's button text, e.g. "Play this digest"
    if intro:
        data["intro"] = intro            # read before the stories when there's no edition
    if latest:
        data["freshness"] = {"timezone": s.timezone, "ready_by": s.ready_by,
                             "runs_url": f"{s.repo_url.rstrip('/')}/actions/workflows/daily.yml" if s.repo_url else ""}
    # Escape "<" so the JSON can't close the <script> element early.
    return ('<script id="briefing-config" type="application/json">'
            + json.dumps(data).replace("<", "\\u003c") + "</script>")


def page(config: Config, content: str, root: str, page_title: str, footer: str = "", script_config: str = "") -> str:
    s = config.settings
    return (
        TEMPLATE.read_text(encoding="utf-8")
        .replace("{{player_config}}", script_config)
        .replace("{{title}}", escape(s.title))
        .replace("{{page_title}}", escape(page_title))
        .replace("{{description}}", escape(s.description))
        .replace("{{root}}", root)
        .replace("{{footer}}", footer)
        .replace("{{content}}", content)
    )


def render_feed_html(edition: Edition, config: Config) -> str:
    """A CSS-free version of an edition for feed readers."""
    def entry(i: Item) -> str:
        body = f"<p>{escape(i.summary)}</p>" if i.summary else (f"<p><em>Original summary:</em> {escape(i.excerpt)}</p>" if i.excerpt else "")
        if i.why:
            body += f"<p><strong>Why it matters:</strong> {escape(i.why)}</p>"
        pdf = f' · <a href="{escape(i.pdf_link)}">PDF</a>' if i.pdf_link else ""
        return (f'<li><p><strong><a href="{escape(i.link)}">{escape(i.title)}</a></strong><br>'
                f"<small>{KIND_LABELS.get(i.kind, i.kind)} · {escape(', '.join(i.sources))}{pdf}</small></p>{body}</li>")

    out = []
    if edition.top:
        out.append(f"<h2>Top {len(edition.top)} today</h2><ul>{''.join(entry(i) for i in edition.top)}</ul>")
    def row(i: Item) -> str:
        line = f" — {escape(i.brief)}" if i.brief else ""
        return f'<li><a href="{escape(i.link)}">{escape(i.title)}</a>{line}</li>'

    for section in config.sections:
        items = edition.sections.get(section.id) or []
        rows = listed(edition, section)
        if items:
            out.append(f"<h2>{escape(section.title)}</h2><ul>{''.join(entry(i) for i in items)}</ul>")
        if rows:
            heading = section.more_title or f"More in {section.title}"
            out.append(f"<h3>{escape(heading)}</h3><ul>{''.join(row(i) for i in rows)}</ul>")
    opps = render_feed_section(edition, config.settings.site_url)
    if opps:
        out.append(opps)
    more = sum(len(edition.more.get(sec.id, [])) for sec in config.sections if not sec.show_all)
    if more:
        url = f"{config.settings.site_url}archive/{edition.date}.html#more"
        out.append(f'<p><a href="{escape(url)}">+ {more} more new items on the web page</a></p>')
    return "".join(out) or "<p>Nothing new since the last edition.</p>"


def build_rss(editions: list[Edition], config: Config, now: datetime) -> bytes:
    s = config.settings
    self_url = s.site_url + "feed.xml"
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = s.title
    ET.SubElement(channel, "link").text = s.site_url or self_url
    ET.SubElement(channel, "description").text = s.description or s.title
    ET.SubElement(channel, "language").text = "en"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(now)
    ET.SubElement(channel, "generator").text = "QC_AI_ML-RSS-Feed"
    ET.SubElement(channel, f"{{{ATOM_NS}}}link", href=self_url, rel="self", type="application/rss+xml")

    for edition in editions[: config.edition.feed_editions]:
        url = f"{s.site_url}archive/{edition.date}.html"
        el = ET.SubElement(channel, "item")
        ET.SubElement(el, "title").text = f"Briefing — {pretty_date(edition.date)}"
        ET.SubElement(el, "link").text = url
        ET.SubElement(el, "guid", isPermaLink="true").text = url
        ET.SubElement(el, "pubDate").text = format_datetime(edition.generated)
        ET.SubElement(el, "description").text = render_feed_html(edition, config)

    ET.indent(rss)
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


def build_opml(config: Config) -> bytes:
    opml = ET.Element("opml", version="2.0")
    head = ET.SubElement(opml, "head")
    ET.SubElement(head, "title").text = f"{config.settings.title} — sources"
    body = ET.SubElement(opml, "body")
    for source in config.sources:
        ET.SubElement(body, "outline", type="rss", text=source.name, title=source.name,
                      xmlUrl=source.url, htmlUrl=source.homepage or source.url)
    ET.indent(opml)
    return ET.tostring(opml, encoding="utf-8", xml_declaration=True)


def write_site(editions: list[Edition], config: Config, results: list[FetchResult], out_dir: str | Path,
               now: datetime, tracker=None, opp_cfg=None, opp_statuses=(), digests=()) -> None:
    """Render the whole site from the editions (newest first)."""
    out = Path(out_dir)
    (out / "archive").mkdir(parents=True, exist_ok=True)

    failed = [r.source.name for r in results if r.error]
    status = f"{len(results) - len(failed)}/{len(results)} sources fetched"
    if failed:
        status += " · unavailable: " + ", ".join(escape(n) for n in failed)
    local = now.astimezone(config.settings.tz)
    footer = f"Built {short_date(local)} {local:%Y, %H:%M} {local:%Z} · {status}"
    targets = frozenset(opp_cfg.target_countries) if opp_cfg else frozenset()

    digests = list(digests)
    by_id = {d.id: d for d in digests}
    days = [e.date for e in editions]
    for n, edition in enumerate(editions):
        prev_day = days[n + 1] if n + 1 < len(days) else None
        next_day = days[n - 1] if n > 0 else None
        html = render_edition(edition, config, prev_day, next_day, archive_prefix="", targets=targets, root="../",
                              digest=by_id.get(edition.digest))
        (out / "archive" / f"{edition.date}.html").write_text(
            page(config, html, "../", pretty_date(edition.date),
                 script_config=player_config(config, edition, root="../")),
            encoding="utf-8")

    if editions:
        latest = editions[0]
        prev_day = days[1] if len(days) > 1 else None
        index = render_edition(latest, config, prev_day, None, archive_prefix="archive/", targets=targets,
                               digest=by_id.get(latest.digest))
    else:
        index = '<p class="empty">The first edition hasn\'t been built yet.</p>'
    (out / "index.html").write_text(
        page(config, index, "", "Today", footer,
             script_config=player_config(config, editions[0] if editions else None, latest=True)),
        encoding="utf-8")
    shutil.copytree(STATIC, out / "static", dirs_exist_ok=True)
    (out / "archive.html").write_text(page(config, render_archive(editions, digests), "", "Archive", footer),
                                      encoding="utf-8")

    # QEC digests: one page each, an index with the latest in full, and their own feed.
    (out / "digest").mkdir(exist_ok=True)
    for d in digests:
        config_js = player_config(config, label="Play this digest",
                                  intro=f"{d.title} for {pretty_range(d.start, d.end)}.")
        (out / "digest" / f"{d.id}.html").write_text(
            page(config, render_digest(d, config), "../", digest_heading(d), script_config=config_js), encoding="utf-8")
    latest_js = (player_config(config, label="Play this digest",
                               intro=f"{digests[0].title} for {pretty_range(digests[0].start, digests[0].end)}.")
                 if digests else "")
    (out / "qec-weekly.html").write_text(
        page(config, render_digest_index(digests, config), "", config.digest.title, footer, script_config=latest_js),
        encoding="utf-8")
    (out / "qec-weekly.xml").write_bytes(build_digest_rss(digests, config, now))

    today = now.astimezone(config.settings.tz).date()
    (out / "opportunities.html").write_text(
        page(config, render_tracker(tracker, opp_cfg, today), "", "QEC opportunities", footer), encoding="utf-8")
    (out / "for-me.html").write_text(
        page(config, render_for_me(tracker, opp_cfg, today), "", "For me", footer), encoding="utf-8")
    if tracker and opp_cfg:
        (out / "opportunities.xml").write_bytes(build_opps_rss(tracker, config, opp_cfg, now))
        (out / "for-me.xml").write_bytes(build_opps_rss(tracker, config, opp_cfg, now, only_for_me=True))

    (out / "feed.xml").write_bytes(build_rss(editions, config, now))
    (out / "sources.opml").write_bytes(build_opml(config))
    (out / "status.json").write_text(json.dumps({
        "updated": now.isoformat(),
        "sources": [{"name": r.source.name, "url": r.source.url, "entries": len(r.entries), "error": r.error}
                    for r in results],
        "opportunity_sources": [{"name": st.name, "kind": st.kind, "url": st.url, "board": st.board,
                                 "entries": st.entries, "error": st.error} for st in opp_statuses],
    }, indent=1), encoding="utf-8")
