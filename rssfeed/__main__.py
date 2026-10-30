"""Build the daily briefing: python -m rssfeed [--dry-run] [--no-ai] [--rebuild-today]."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone

from . import opportunities as opps
from .config import load_config
from .curate import build_edition
from .fetch import fetch_all
from .process import collect_items
from .render import write_site
from .state import Store
from .summarize import Providers, SummaryCache, summarize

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


def top_up_summaries(edition, config, store: Store, providers: Providers, today: str, args) -> int:
    """On a later run the same day, summarise picks that the first run couldn't (e.g. rate-limited)."""
    missing = [i for i in edition.picked() if not i.summary]
    if not missing or args.no_ai or not providers.available():
        return 0
    cache = SummaryCache(store.load_summaries())
    filled = summarize(missing, config.summaries, cache, today, providers,
                       timeout=config.settings.request_timeout * 2)
    if filled and not args.dry_run:
        store.save_summaries(cache.data)
        store.save_edition(edition)
    return filled


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the daily quantum computing + AI briefing.")
    parser.add_argument("--config", default="feeds.yaml", help="path to feeds.yaml")
    parser.add_argument("--opportunities", default="opportunities.yaml", help="path to opportunities.yaml")
    parser.add_argument("--root", default=".", help="where state/ and editions/ live")
    parser.add_argument("--out", default="public", help="output directory for the site")
    parser.add_argument("--dry-run", action="store_true", help="build the site but don't save state or the edition")
    parser.add_argument("--no-ai", action="store_true", help="skip AI summaries (use original excerpts)")
    parser.add_argument("--rebuild-today", action="store_true", help="replace today's edition if it already exists")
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

    def finish(code: int) -> int:
        if tracker and not args.dry_run:
            store.save_opportunities(tracker.to_dict())
        write_site(editions, config, results, args.out, now, tracker=tracker, opp_cfg=opp_cfg,
                   opp_statuses=opp_statuses)
        return code

    if store.has_edition(today) and not args.rebuild_today:
        edition = next(e for e in editions if e.date == today)
        filled = top_up_summaries(edition, config, store, providers, today, args)
        print(f"Edition {today} already exists; updated the opportunities tracker"
              + (f", added {filled} missing AI summaries" if filled else "") + " and re-rendered the site.")
        return finish(0)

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

    editions = [edition] + [e for e in editions if e.date != today]
    editions.sort(key=lambda e: e.date, reverse=True)

    if not args.dry_run:
        for item_id in [i.id for i in edition.all_items()] + edition.hidden_ids:
            seen.setdefault(item_id, today)
        store.save_seen(seen, today, config.edition.seen_retention_days)
        cache.prune(set(seen))
        store.save_summaries(cache.data)
        store.save_edition(edition)

    more = len(edition.all_items()) - len(picked)
    print(
        f"Edition {today}: {len(picked)} picks ({summarised} with AI summaries), {more} more, "
        f"{edition.hidden} skipped · {len(results) - failed}/{len(results)} sources"
        + (f" · {len(tracker.items)} open opportunities, {len(edition.opportunities)} new in edition" if tracker else "")
        + (" · dry run, nothing saved" if args.dry_run else "")
    )
    return finish(0)


if __name__ == "__main__":
    sys.exit(main())
