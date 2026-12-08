"""Build the daily briefing: python -m rssfeed [--dry-run] [--no-ai] [--rebuild-today]."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timezone

from . import digest as digest_mod
from . import opportunities as opps
from .config import load_config
from .curate import build_edition
from .fetch import fetch_all
from .process import collect_items
from .render import write_site
from .state import Store
from .summarize import Providers, SummaryCache, summarize, summarize_brief

log = logging.getLogger("rssfeed")


def update_opportunities(args, config, store: Store, items, today: str, providers: Providers):
    """Fetch opportunity sources and update the tracker. Runs on every build."""
    opp_cfg = opps.load_opportunity_config(args.opportunities)
    if not opp_cfg:
        return None, None, []
    tracker = opps.Tracker(store.load_opportunities())
    pruned = tracker.prune(config, opp_cfg)
    if pruned:
        log.info("opportunities: dropped %d stored items that no longer pass the filters", pruned)
    postings, boards, statuses, pages = opps.collect(config, opp_cfg, tracker.boards, today)
    postings += opps.from_news(items, config, opp_cfg, today)

    new = [o for o in postings if o.id not in tracker.items]
    if new and providers.available() and config.summaries.enabled and not args.no_ai:
        done = opps.enrich(new, providers, today)
        log.info("opportunities: %d/%d new postings enriched", done, len(new))

    tracker.boards.update(boards)
    ok_sources = {s.name for s in statuses if not s.error and s.kind != "watch"}
    tracker.update(postings, opps.watched_programs(opp_cfg, config, today), ok_sources, pages, opp_cfg, today)
    return tracker, opp_cfg, statuses


TOP_UP_DAYS = 2        # also fill summary gaps in this many earlier editions
TOP_UP_REQUESTS = 4    # extra AI requests a daily run may spend on that


def listed_items(edition, config) -> list:
    """Items of `show_all` sections listed beyond the picks (they get one-line summaries)."""
    return [i for sec in config.sections if sec.show_all for i in edition.more.get(sec.id, [])]


def top_up_summaries(editions, config, cache: SummaryCache, providers: Providers, today: str, args,
                     max_requests: int | None = None) -> list:
    """Summarise picks (and one-liners) that an earlier run couldn't: a provider was down or rate-limited.

    Returns the editions that gained summaries, so the caller can save them.
    """
    if args.no_ai or not config.summaries.enabled or not providers.available():
        return []
    missing = [(e, i) for e in editions for i in e.picked() if not i.summary]
    if max_requests is not None:
        missing = missing[: config.summaries.batch_size * max_requests]
    if missing:
        summarize([i for _, i in missing], config.summaries, cache, today, providers,
                  timeout=config.settings.request_timeout * 2)
    briefs = [(e, i) for e in editions for i in listed_items(e, config) if not i.brief]
    if briefs:
        summarize_brief([i for _, i in briefs], config.summaries, cache, today, providers,
                        max_requests=1 if max_requests is not None else None,
                        timeout=config.settings.request_timeout * 2)
    changed = []
    for e, i in missing + briefs:
        if (i.summary or i.brief) and all(e is not c for c in changed):
            changed.append(e)
    if changed:
        log.info("summaries: filled gaps in %s", ", ".join(e.date for e in changed))
    return changed


def update_digests(args, config, store: Store, editions, providers: Providers, today: str, now: datetime) -> list:
    """Build the weekly digest when it's due, and a catch-up digest if one was asked for.

    Returns all digests, newest first. The edition of a weekly digest's last day links to it.
    """
    digests = store.load_digests()
    if not config.digest.enabled:
        return digests
    jobs = []
    if args.qec_digest_range:
        try:
            start, end = digest_mod.parse_range(args.qec_digest_range)
            jobs.append((f"{start}_{end}", start, end, False))
        except ValueError as exc:
            print(f"Not building the catch-up digest: {exc}", file=sys.stderr)
    weekly = digest_mod.due(config, date.fromisoformat(today), digests, args.rebuild_today)
    if weekly:
        jobs.append((*weekly, True))
    if not jobs:
        return digests

    cache = SummaryCache(store.load_summaries())
    for digest_id, start, end, link in jobs:
        others = [d for d in digests if d.id != digest_id]
        try:
            built = digest_mod.build_digest(config, digest_id, start, end, editions, others, providers, cache,
                                            today, now, use_ai=not args.no_ai)
        except Exception:  # the digest must never cost us the daily edition
            log.exception("digest %s failed", digest_id)
            continue
        print(f"Digest {digest_id}: {len(built.items)} items in {len(built.groups)} themes"
              + (" (with overview)" if built.overview else ""))
        digests = sorted([built] + others, key=lambda d: (d.end, d.id), reverse=True)
        if not args.dry_run:
            store.save_digest(built)
        for e in editions:
            if link and e.date == built.end and e.digest != built.id:
                e.digest = built.id
                if not args.dry_run:
                    store.save_edition(e)
    if not args.dry_run:
        store.save_summaries(cache.data)
    return digests


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the daily quantum computing + AI briefing.")
    parser.add_argument("--config", default="feeds.yaml", help="path to feeds.yaml")
    parser.add_argument("--opportunities", default="opportunities.yaml", help="path to opportunities.yaml")
    parser.add_argument("--root", default=".", help="where state/ and editions/ live")
    parser.add_argument("--out", default="public", help="output directory for the site")
    parser.add_argument("--dry-run", action="store_true", help="build the site but don't save state or the edition")
    parser.add_argument("--no-ai", action="store_true", help="skip AI summaries (use original excerpts)")
    parser.add_argument("--rebuild-today", action="store_true", help="replace today's edition if it already exists")
    parser.add_argument("--qec-digest-range", default="", metavar="START..END",
                        help="also build a one-off QEC digest for these dates, e.g. 2026-11-06..2026-11-19")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")

    config = load_config(args.config)
    store = Store(args.root)
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(config.settings.tz).date().isoformat()
    editions = store.load_editions()

    results = fetch_all(config.sources, config.settings)
    failed = sum(1 for r in results if r.error)
    items = collect_items(results, config, now)

    providers = Providers(config.summaries)  # shared, so a provider that hits its quota is skipped everywhere
    tracker, opp_cfg, opp_statuses = update_opportunities(args, config, store, items, today, providers)

    def finish(code: int, digests=()) -> int:
        if tracker and not args.dry_run:
            store.save_opportunities(tracker.to_dict())
        write_site(editions, config, results, args.out, now, tracker=tracker, opp_cfg=opp_cfg,
                   opp_statuses=opp_statuses, digests=digests or store.load_digests())
        return code

    if store.has_edition(today) and not args.rebuild_today:
        # Today's edition (newest) and the ones before it.
        cache = SummaryCache(store.load_summaries())
        changed = top_up_summaries(editions[: 1 + TOP_UP_DAYS], config, cache, providers, today, args)
        if changed and not args.dry_run:
            store.save_summaries(cache.data)
            for e in changed:
                store.save_edition(e)
        print(f"Edition {today} already exists; updated the opportunities tracker"
              + (f", added missing AI summaries to {', '.join(e.date for e in changed)}" if changed else "")
              + " and re-rendered the site.")
        return finish(0, update_digests(args, config, store, editions, providers, today, now))

    if failed == len(results):
        print("Every source failed to fetch; not building an edition.", file=sys.stderr)
        return finish(1)

    seen = store.load_seen()
    if args.rebuild_today:
        seen = {k: v for k, v in seen.items() if v != today}

    edition = build_edition(items, set(seen), config, now)

    if tracker:
        if args.rebuild_today:
            for o in tracker.items.values():
                if o.announced == today:
                    o.announced = ""
        fresh = tracker.announce(today, opp_cfg.target_countries)
        edition.opportunities = [o.to_dict() for o in fresh[: opp_cfg.max_in_edition]]
        edition.opportunities_more = max(0, len(fresh) - opp_cfg.max_in_edition)

    cache = SummaryCache(store.load_summaries())
    picked = edition.picked()
    if args.no_ai:
        summarised = sum(cache.apply(i) for i in picked)
    else:
        summarised = summarize(picked, config.summaries, cache, today, providers,
                               timeout=config.settings.request_timeout * 2)
    # One-liners for the rest of the QEC section (with --no-ai only from the cache).
    summarize_brief(listed_items(edition, config), config.summaries, cache, today, providers,
                    max_requests=0 if args.no_ai else None, timeout=config.settings.request_timeout * 2)

    editions = [edition] + [e for e in editions if e.date != today]
    editions.sort(key=lambda e: e.date, reverse=True)
    # Gaps that earlier editions were left with (e.g. yesterday's provider outage).
    earlier = [e for e in editions if e.date < today][:TOP_UP_DAYS]
    changed = top_up_summaries(earlier, config, cache, providers, today, args, max_requests=TOP_UP_REQUESTS)

    if not args.dry_run:
        for item_id in [i.id for i in edition.all_items()] + edition.hidden_ids:
            seen.setdefault(item_id, today)
        store.save_seen(seen, today, config.edition.seen_retention_days)
        cache.prune(set(seen))
        store.save_summaries(cache.data)
        store.save_edition(edition)
        for e in changed:
            store.save_edition(e)

    more = len(edition.all_items()) - len(picked)
    print(
        f"Edition {today}: {len(picked)} picks ({summarised} with AI summaries), {more} more, "
        f"{edition.hidden} skipped · {len(results) - failed}/{len(results)} sources"
        + (f" · {len(tracker.items)} open opportunities, {len(edition.opportunities)} new in edition" if tracker else "")
        + (" · dry run, nothing saved" if args.dry_run else "")
    )
    return finish(0, update_digests(args, config, store, editions, providers, today, now))


if __name__ == "__main__":
    sys.exit(main())
