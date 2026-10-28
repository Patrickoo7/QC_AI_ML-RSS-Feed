"""Build the daily briefing: python -m rssfeed [--dry-run] [--no-ai] [--rebuild-today]."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone

from .config import load_config
from .curate import build_edition
from .fetch import fetch_all
from .process import collect_items
from .render import write_site
from .state import Store
from .summarize import SummaryCache, summarize

log = logging.getLogger("rssfeed")


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the daily quantum computing + AI briefing.")
    parser.add_argument("--config", default="feeds.yaml", help="path to feeds.yaml")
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

    if store.has_edition(today) and not args.rebuild_today:
        print(f"Edition {today} already exists; re-rendering the site only.")
        write_site(editions, config, results, args.out, now)
        return 0

    if failed == len(results):
        print("Every source failed to fetch; not building an edition.", file=sys.stderr)
        write_site(editions, config, results, args.out, now)
        return 1

    seen = store.load_seen()
    if args.rebuild_today:
        seen = {k: v for k, v in seen.items() if v != today}

    items = collect_items(results, config, now)
    edition = build_edition(items, set(seen), config, now)

    cache = SummaryCache(store.load_summaries())
    picked = edition.picked()
    if args.no_ai:
        summarised = sum(cache.apply(i) for i in picked)
    else:
        summarised = summarize(picked, config.summaries, cache, today, timeout=config.settings.request_timeout * 2)

    editions = [edition] + [e for e in editions if e.date != today]
    editions.sort(key=lambda e: e.date, reverse=True)

    if not args.dry_run:
        for item_id in [i.id for i in edition.all_items()] + edition.hidden_ids:
            seen.setdefault(item_id, today)
        store.save_seen(seen, today, config.edition.seen_retention_days)
        cache.prune(set(seen))
        store.save_summaries(cache.data)
        store.save_edition(edition)

    write_site(editions, config, results, args.out, now)

    more = len(edition.all_items()) - len(picked)
    print(
        f"Edition {today}: {len(picked)} picks ({summarised} with AI summaries), {more} more, "
        f"{edition.hidden} skipped · {len(results) - failed}/{len(results)} sources"
        + (" · dry run, nothing saved" if args.dry_run else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
