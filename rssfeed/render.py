"""Write the aggregated items out as RSS feeds, JSON, OPML and an HTML page."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import format_datetime
from html import escape
from itertools import groupby
from pathlib import Path

from .config import Config
from .fetch import FetchResult
from .models import Item

ATOM_NS = "http://www.w3.org/2005/Atom"
ET.register_namespace("atom", ATOM_NS)

ALL_FEED = "feed.xml"
TEMPLATE = Path(__file__).with_name("template.html")


def feed_filename(category_id: str | None) -> str:
    return ALL_FEED if category_id is None else f"feed-{category_id}.xml"


def build_rss(items: list[Item], config: Config, category_id: str | None, now: datetime) -> bytes:
    s = config.settings
    title = s.title if category_id is None else f"{s.title} — {config.categories[category_id].title}"
    self_url = s.site_url + feed_filename(category_id)

    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = title
    ET.SubElement(channel, "link").text = s.site_url or self_url
    ET.SubElement(channel, "description").text = s.description or title
    ET.SubElement(channel, "language").text = "en"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(now)
    ET.SubElement(channel, "generator").text = "QC_AI_ML-RSS-Feed"
    ET.SubElement(channel, f"{{{ATOM_NS}}}link", href=self_url, rel="self", type="application/rss+xml")

    for item in items[: s.max_items_per_feed]:
        el = ET.SubElement(channel, "item")
        ET.SubElement(el, "title").text = item.title
        ET.SubElement(el, "link").text = item.link
        ET.SubElement(el, "guid", isPermaLink="false").text = item.id
        ET.SubElement(el, "pubDate").text = format_datetime(item.published)
        if item.summary:
            ET.SubElement(el, "description").text = item.summary
        for cid in sorted(item.categories):
            ET.SubElement(el, "category").text = config.categories[cid].title
        ET.SubElement(el, "source", url=s.site_url + ALL_FEED).text = ", ".join(item.sources)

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


def _render_item(item: Item, config: Config) -> str:
    cats = sorted(item.categories)
    tags = "".join(
        f'<span class="tag tag-{escape(c)}">{escape(config.categories[c].title)}</span>' for c in cats
    )
    summary = f'<p class="summary">{escape(item.summary)}</p>' if item.summary else ""
    return (
        f'<li class="item" data-cats="{escape(" ".join(cats))}">'
        f'<a class="title" href="{escape(item.link)}" target="_blank" rel="noopener">{escape(item.title)}</a>'
        f'<div class="meta">{tags}<span class="src">{escape(", ".join(item.sources))}</span>'
        f'<time datetime="{item.published.isoformat()}">{item.published:%H:%M} UTC</time></div>'
        f"{summary}</li>"
    )


def build_html(items: list[Item], config: Config, results: list[FetchResult], now: datetime) -> str:
    s = config.settings
    days = []
    for day, group in groupby(items, key=lambda i: i.published.date()):
        rendered = "".join(_render_item(i, config) for i in group)
        days.append(f'<section class="day"><h2>{day:%A, %d %B %Y}</h2><ul>{rendered}</ul></section>')

    tabs = ['<button class="tab active" data-cat="">All</button>'] + [
        f'<button class="tab" data-cat="{escape(cid)}">{escape(c.title)}</button>'
        for cid, c in config.categories.items()
    ]
    feeds = [f'<a href="{ALL_FEED}">All</a>'] + [
        f'<a href="{feed_filename(cid)}">{escape(c.title)}</a>' for cid, c in config.categories.items()
    ]
    alt_links = "\n".join(
        f'<link rel="alternate" type="application/rss+xml" title="{escape(t)}" href="{f}">'
        for t, f in [(s.title, ALL_FEED)]
        + [(f"{s.title} — {c.title}", feed_filename(cid)) for cid, c in config.categories.items()]
    )
    failed = [r.source.name for r in results if r.error]
    status = f"{len(results) - len(failed)}/{len(results)} sources fetched"
    if failed:
        status += " · unavailable: " + ", ".join(escape(n) for n in failed)

    return (
        TEMPLATE.read_text(encoding="utf-8")
        .replace("{{title}}", escape(s.title))
        .replace("{{description}}", escape(s.description))
        .replace("{{alt_links}}", alt_links)
        .replace("{{tabs}}", "".join(tabs))
        .replace("{{feeds}}", " · ".join(feeds))
        .replace("{{count}}", str(len(items)))
        .replace("{{updated}}", f"{now:%d %b %Y, %H:%M} UTC")
        .replace("{{status}}", status)
        .replace("{{days}}", "".join(days) or '<p class="empty">No items yet.</p>')
    )


def write_outputs(items: list[Item], config: Config, results: list[FetchResult], out_dir: str | Path, now: datetime) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    (out / ALL_FEED).write_bytes(build_rss(items, config, None, now))
    for cid in config.categories:
        subset = [i for i in items if cid in i.categories]
        (out / feed_filename(cid)).write_bytes(build_rss(subset, config, cid, now))

    (out / "items.json").write_text(
        json.dumps({"updated": now.isoformat(), "items": [i.to_dict() for i in items]}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    (out / "status.json").write_text(
        json.dumps(
            {
                "updated": now.isoformat(),
                "sources": [
                    {"name": r.source.name, "url": r.source.url, "entries": len(r.entries), "error": r.error}
                    for r in results
                ],
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    (out / "sources.opml").write_bytes(build_opml(config))
    (out / "index.html").write_text(build_html(items, config, results, now), encoding="utf-8")
