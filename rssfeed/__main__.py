"""Command-line entry point: python -m rssfeed [--config feeds.yaml] [--out public]."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

from .config import load_config
from .fetch import fetch_all
from .models import Item
from .process import build_items
from .render import write_outputs

log = logging.getLogger("rssfeed")


def load_previous(location: str | None, timeout: int) -> list[Item]:
    """Read items.json from a previous build (local path or URL); empty on any failure."""
    if not location:
        return []
    try:
        if location.startswith(("http://", "https://")):
            resp = requests.get(location, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
        else:
            data = json.loads(Path(location).read_text(encoding="utf-8"))
        items = [Item.from_dict(d) for d in data.get("items", [])]
        log.info("loaded %d items from previous build", len(items))
        return items
    except Exception as exc:
        log.warning("could not load previous items from %s: %s", location, exc)
        return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate quantum computing, AI and ML feeds.")
    parser.add_argument("--config", default="feeds.yaml", help="path to feeds.yaml")
    parser.add_argument("--out", default="public", help="output directory")
    parser.add_argument("--previous", help="items.json from the last build (path or URL) to carry items forward")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")

    config = load_config(args.config)
    now = datetime.now(timezone.utc)
    results = fetch_all(config.sources, config.settings)
    previous = load_previous(args.previous, config.settings.request_timeout)
    items = build_items(results, config, now=now, previous=previous)
    write_outputs(items, config, results, args.out, now)

    failed = sum(1 for r in results if r.error)
    print(f"{len(items)} items from {len(results) - failed}/{len(results)} sources -> {args.out}/")
    # Only fail the build if every source failed; a few flaky feeds are normal.
    return 1 if failed == len(results) else 0


if __name__ == "__main__":
    sys.exit(main())
