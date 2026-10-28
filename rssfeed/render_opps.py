"""HTML and RSS for the QEC opportunities tracker."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date, datetime
from email.utils import format_datetime
from html import escape

from .config import Config
from .opportunities import TYPES, Opportunity, OpportunityConfig, Tracker, for_me, road_to_phd

ATOM_NS = "http://www.w3.org/2005/Atom"


def _date(d: str) -> str:
    x = date.fromisoformat(d)
    return f"{x.day} {x:%b %Y}"


def _countdown(deadline: str, today: date) -> str:
    days = (date.fromisoformat(deadline) - today).days
    if days == 0:
        return "today"
    return f"in {days} day{'s' if days != 1 else ''}"


def badges(o: Opportunity, targets: set[str]) -> str:
    out = [f'<span class="b b-type">{escape(TYPES.get(o.type, o.type))}</span>']
    reason = for_me(o, targets)
    if reason:
        out.append(f'<span class="b b-me">For you · {escape(reason)}</span>')
    out.append('<span class="b b-qec">QEC</span>' if o.qec else '<span class="b">Related</span>')
    if o.type == "phd" and o.country in targets:
        out.append('<span class="b b-target">Target country</span>')
    if o.country:
        out.append(f'<span class="b">{escape(o.country)}</span>')
    if o.remote:
        out.append('<span class="b">Remote</span>')
    if o.paid:
        out.append('<span class="b b-paid">Paid</span>')
    if o.updated:
        out.append(f'<span class="b b-new">Page updated {_date(o.updated)}</span>')
    return "".join(out)


def render_card(o: Opportunity, today: date, targets: set[str], tracker: bool = False) -> str:
    details = []
    if o.deadline:
        label = "Next deadline" if o.program else "Deadline"
        soon = (date.fromisoformat(o.deadline) - today).days <= 14
        details.append(f'<span class="{"due soon" if soon else "due"}">{label}: {_date(o.deadline)} '
                       f'({_countdown(o.deadline, today)})</span>')
    elif not o.program:
        details.append('<span>No deadline listed</span>')
    if o.window:
        details.append(f"<span>{escape(o.window)}</span>")
    if o.stipend:
        details.append(f"<span>Stipend: {escape(o.stipend)}</span>")
    if o.eligibility:
        details.append(f"<span>Who can apply: {escape(o.eligibility)}</span>")
    if o.program:
        details.append(f"<span>Source: your watchlist · added {_date(o.first_seen)}</span>")
    else:
        listed = f"listed since {_date(o.first_seen)}"
        if o.last_seen != o.first_seen:
            listed += f", still listed on {_date(o.last_seen)}"
        details.append(f"<span>Source: {escape(o.source)} · {listed}</span>")

    summary = f'<p class="summary">{escape(o.summary)}</p>' if o.summary else ""
    marks = ""
    if tracker:
        marks = ('<div class="marks">'
                 '<button data-mark="interested">☆ Interested</button>'
                 '<button data-mark="applied">✓ Applied</button>'
                 '<button data-mark="hidden">Hide</button></div>')
    attrs = (f'data-id="{escape(o.id)}" data-type="{escape(o.type)}" data-qec="{int(o.qec)}" '
             f'data-target="{int(o.type == "phd" and o.country in targets)}" data-first="{escape(o.first_seen)}"')
    return (
        f'<article class="card opp" {attrs}><div class="badges">{badges(o, targets)}</div>'
        f'<h3><a href="{escape(o.link)}" target="_blank" rel="noopener">{escape(o.title)}</a></h3>'
        f'{summary}<div class="details">{"".join(details)}</div>{marks}</article>'
    )


def render_edition_section(edition, today: date, targets: set[str], root: str) -> str:
    if not edition.opportunities:
        return ""
    cards = "".join(render_card(Opportunity.from_dict(d), today, targets) for d in edition.opportunities)
    more = (f'<p class="blurb"><a href="{root}opportunities.html">+ {edition.opportunities_more} more on the tracker →</a></p>'
            if edition.opportunities_more else
            f'<p class="blurb"><a href="{root}opportunities.html">Open the tracker →</a></p>')
    return (f'<section id="opportunities"><h2>QEC opportunities</h2>'
            f'<p class="blurb">New PhD places, internships, jobs, events and grants since the last edition.</p>'
            f'{cards}{more}</section>')


def render_feed_section(edition, site_url: str) -> str:
    if not edition.opportunities:
        return ""
    rows = []
    for d in edition.opportunities:
        o = Opportunity.from_dict(d)
        bits = [TYPES.get(o.type, o.type), "QEC" if o.qec else "Related"]
        bits += [b for b in (o.country, "Remote" if o.remote else "", "Paid" if o.paid else "") if b]
        if o.deadline:
            bits.append(f"deadline {_date(o.deadline)}")
        rows.append(f'<li><a href="{escape(o.link)}">{escape(o.title)}</a><br><small>{escape(" · ".join(bits))}</small></li>')
    more = f" (+{edition.opportunities_more} more)" if edition.opportunities_more else ""
    return (f'<h2>QEC opportunities</h2><ul>{"".join(rows)}</ul>'
            f'<p><a href="{escape(site_url)}opportunities.html">Open the tracker{more}</a></p>')


def _road(cfg: OpportunityConfig, items: list[Opportunity], today: date) -> str:
    r = road_to_phd(cfg.target_start, today)
    opens = r["window_open"]
    if r["months_to_open"] > 0:
        when = f'opens in about {r["months_to_open"]} month{"s" if r["months_to_open"] != 1 else ""}'
    elif today < r["window_close"]:
        when = "is open now"
    else:
        when = "has mostly passed. Look for positions with a later start"
    upcoming = [o for o in items if o.deadline][:3]
    rows = "".join(
        f'<li><a href="{escape(o.link)}" target="_blank" rel="noopener">{escape(o.title)}</a> '
        f'<span class="src">{_date(o.deadline)} ({_countdown(o.deadline, today)})</span></li>' for o in upcoming)
    return (
        f'<div class="road"><h2>Road to a {r["start"]:%B %Y} PhD</h2>'
        f'<p>PhD positions starting around {r["start"]:%B %Y} are usually advertised 3–9 months ahead, so the main '
        f'application window is roughly <strong>{opens:%B %Y} – {r["window_close"]:%B %Y}</strong>. It {when}.</p>'
        f'<p>Until then, build a QEC track record: a mentorship or open-source project, a research internship, '
        f'and getting to know the groups you\'d like to join.</p>'
        + (f'<h3>Next deadlines</h3><ul>{rows}</ul>' if rows else "")
        + "</div>"
    )


IO_BLOCK = ('<div class="io"><p>Your Interested / Applied / Hidden marks are saved in this browser and shared '
            'by the For me and Opportunities pages. To move them to another device, export here and import there.</p>'
            '<button id="export">Export marks</button> <button id="import">Import marks</button>'
            '<input type="file" id="import-file" accept="application/json" hidden></div>')

TRACKER_SCRIPT = """
<script>
(() => {
  const KEY = "qec-tracker-marks", VISIT = "qec-tracker-last-visit";
  const load = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } };
  const save = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} };
  let marks = load(KEY, {});
  const lastVisit = load(VISIT, null);
  save(VISIT, new Date().toISOString().slice(0, 10));
  const cards = [...document.querySelectorAll(".opp")];
  const state = { type: "", qec: false, target: false, status: "", hidden: false };

  function paint() {
    let shown = 0;
    for (const c of cards) {
      const m = marks[c.dataset.id] || "";
      c.dataset.mark = m;
      c.querySelectorAll("[data-mark]").forEach(b => b.classList.toggle("on", b.dataset.mark === m));
      c.classList.toggle("is-new", !!lastVisit && c.dataset.first > lastVisit);
      const ok = (!state.type || c.dataset.type === state.type)
        && (!state.qec || c.dataset.qec === "1")
        && (!state.target || c.dataset.target === "1")
        && (state.hidden ? m === "hidden" : m !== "hidden" && (!state.status || m === state.status));
      c.hidden = !ok;
      if (ok) shown++;
    }
    document.getElementById("opp-count").textContent = shown + " shown";
    document.querySelectorAll(".chip[data-type]").forEach(b => b.classList.toggle("on", b.dataset.type === state.type));
    document.querySelectorAll(".chip[data-toggle]").forEach(b => b.classList.toggle("on", !!state[b.dataset.toggle]));
    document.querySelectorAll(".chip[data-status]").forEach(b => b.classList.toggle("on", b.dataset.status === state.status));
  }

  document.querySelectorAll(".chip[data-type]").forEach(b => b.onclick = () => { state.type = b.dataset.type; paint(); });
  document.querySelectorAll(".chip[data-toggle]").forEach(b => b.onclick = () => { state[b.dataset.toggle] = !state[b.dataset.toggle]; paint(); });
  document.querySelectorAll(".chip[data-status]").forEach(b => b.onclick = () => {
    state.status = state.status === b.dataset.status ? "" : b.dataset.status; paint(); });
  cards.forEach(c => c.querySelectorAll("[data-mark]").forEach(b => b.onclick = () => {
    const id = c.dataset.id;
    if (marks[id] === b.dataset.mark) delete marks[id]; else marks[id] = b.dataset.mark;
    save(KEY, marks); paint();
  }));

  document.getElementById("export").onclick = () => {
    const blob = new Blob([JSON.stringify(marks, null, 1)], { type: "application/json" });
    const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: "qec-tracker-marks.json" });
    a.click(); URL.revokeObjectURL(a.href);
  };
  const file = document.getElementById("import-file");
  document.getElementById("import").onclick = () => file.click();
  file.onchange = async () => {
    try {
      const incoming = JSON.parse(await file.files[0].text());
      if (incoming && typeof incoming === "object") { marks = { ...marks, ...incoming }; save(KEY, marks); paint(); }
    } catch { alert("That file isn't a marks export."); }
    file.value = "";
  };
  paint();
})();
</script>
"""


def render_tracker(tracker: Tracker | None, cfg: OpportunityConfig | None, today: date) -> str:
    if not tracker or not cfg:
        return '<p class="empty">The opportunities tracker isn\'t set up (no opportunities.yaml).</p>'
    targets = set(cfg.target_countries)
    items = tracker.open_items(cfg.target_countries)
    counts = {t: sum(1 for o in items if o.type == t) for t in TYPES}
    chips = ['<button class="chip" data-type="">All</button>'] + [
        f'<button class="chip" data-type="{t}">{escape(label)} ({counts[t]})</button>'
        for t, label in TYPES.items() if counts[t]
    ]
    toggles = ('<button class="chip" data-toggle="qec">QEC only</button>'
               '<button class="chip" data-toggle="target">Target-country PhDs</button>'
               '<button class="chip" data-status="interested">☆ Interested</button>'
               '<button class="chip" data-status="applied">✓ Applied</button>'
               '<button class="chip" data-toggle="hidden">Hidden</button>')
    cards = "".join(render_card(o, today, targets, tracker=True) for o in items)
    return (
        f'<div class="edition-head"><p class="date">QEC opportunities</p>'
        f'<p class="stats">{len(items)} open · sorted by deadline · <span id="opp-count"></span></p></div>'
        + '<p class="blurb">Everything the tracker found. The ones that fit your plans are on '
          '<a href="for-me.html">For me</a>.</p>'
        + f'<nav class="toc filters">{"".join(chips)}</nav><div class="toggles">{toggles}</div>'
        + (cards or '<p class="empty">No open opportunities yet.</p>')
        + IO_BLOCK + TRACKER_SCRIPT
    )


FOR_ME_GROUPS = [
    ("PhD positions", lambda r: "PhD" in r),
    ("Research internships", lambda r: r == "Research internship"),
    ("QEC roles", lambda r: r == "QEC role"),
    ("Programs, scholarships & events", lambda r: True),
]


def render_for_me(tracker: Tracker | None, cfg: OpportunityConfig | None, today: date) -> str:
    if not tracker or not cfg:
        return '<p class="empty">The opportunities tracker isn\'t set up (no opportunities.yaml).</p>'
    targets = set(cfg.target_countries)
    items = [o for o in tracker.open_items(cfg.target_countries) if for_me(o, targets)]
    sections, used = [], set()
    for title, test in FOR_ME_GROUPS:
        group = [o for o in items if o.id not in used and test(for_me(o, targets))]
        used |= {o.id for o in group}
        if group:
            cards = "".join(render_card(o, today, targets, tracker=True) for o in group)
            sections.append(f'<section><h2>{escape(title)} ({len(group)})</h2>{cards}</section>')
    toggles = ('<button class="chip" data-status="interested">☆ Interested</button>'
               '<button class="chip" data-status="applied">✓ Applied</button>'
               '<button class="chip" data-toggle="hidden">Hidden</button>')
    return (
        f'<div class="edition-head"><p class="date">For me</p>'
        f'<p class="stats">{len(items)} open opportunities that fit your plans · <span id="opp-count"></span></p></div>'
        + _road(cfg, items, today)
        + '<p class="blurb">QEC PhDs anywhere, PhDs close to QEC in your target countries, research internships, '
          'QEC roles and your watchlist. Each stays here until its deadline passes or it disappears from its '
          'board, which usually means applications have closed.</p>'
        + f'<div class="toggles">{toggles}</div>'
        + ("".join(sections) or '<p class="empty">Nothing that fits yet. New matches appear here daily.</p>')
        + IO_BLOCK + TRACKER_SCRIPT
    )


def build_opps_rss(tracker: Tracker, config: Config, cfg: OpportunityConfig, now: datetime,
                   only_for_me: bool = False) -> bytes:
    s = config.settings
    page_name = "for-me" if only_for_me else "opportunities"
    self_url = s.site_url + f"{page_name}.xml"
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = f"{s.title} — {'For me' if only_for_me else 'QEC opportunities'}"
    ET.SubElement(channel, "link").text = s.site_url + f"{page_name}.html"
    ET.SubElement(channel, "description").text = "PhD places, internships, jobs, events and grants in quantum error correction."
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(now)
    ET.SubElement(channel, f"{{{ATOM_NS}}}link", href=self_url, rel="self", type="application/rss+xml")
    pool = [o for o in tracker.items.values() if not only_for_me or for_me(o, cfg.target_countries)]
    items = sorted(pool, key=lambda o: (o.first_seen, o.title), reverse=True)[:200]
    for o in items:
        el = ET.SubElement(channel, "item")
        prefix = f"[{TYPES.get(o.type, o.type)}{' · QEC' if o.qec else ''}]"
        ET.SubElement(el, "title").text = f"{prefix} {o.title}"
        ET.SubElement(el, "link").text = o.link
        ET.SubElement(el, "guid", isPermaLink="false").text = o.id
        ET.SubElement(el, "pubDate").text = format_datetime(datetime.fromisoformat(o.first_seen).replace(tzinfo=now.tzinfo))
        bits = [b for b in (o.country, "Remote" if o.remote else "", "Paid" if o.paid else "",
                            f"Deadline {_date(o.deadline)}" if o.deadline else "", o.window, o.summary) if b]
        ET.SubElement(el, "description").text = " · ".join(bits)
    ET.indent(rss)
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)
