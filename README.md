# QC_AI_ML-RSS-Feed

An RSS feed of the latest developments in **quantum computing**, **artificial intelligence** and **machine learning**.

It pulls from arXiv, research lab blogs, industry news sites and well-known newsletters. It cleans up and de-duplicates the items, tags each one by topic, and publishes:

| File | What it is |
|---|---|
| `feed.xml` | Everything, as one RSS feed |
| `feed-quantum.xml`, `feed-ai.xml`, `feed-ml.xml` | One RSS feed per topic |
| `index.html` | A web page with topic tabs and search |
| `items.json` | All items as JSON, for building on top of |
| `sources.opml` | The source list, to import into any feed reader |
| `status.json` | Which sources were fetched and which failed |

A GitHub Action rebuilds everything every 3 hours and publishes it to GitHub Pages. You don't need a server.

## Subscribe

Once Pages is set up (see below), add one of these to any feed reader (Feedly, Inoreader, NetNewsWire, Thunderbird…):

- https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/feed.xml
- https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/feed-quantum.xml
- https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/feed-ai.xml
- https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/feed-ml.xml

## One-time setup: GitHub Pages

1. In the repo, open **Settings → Pages** and set **Source** to **GitHub Actions**.
2. Merge to `main`, or open **Actions → Build and publish feed → Run workflow**.

## Run locally

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m rssfeed -v            # writes everything to ./public
python -m pytest                # run the tests
```

Open `public/index.html` in a browser to see the page.

## Customising

Everything is set in [`feeds.yaml`](feeds.yaml):

- **Add or remove a source:** add an entry under `sources` with a `name`, a feed `url` and a `category`.
  - `category: quantum` (or `ai` or `ml`): every item from that source goes into that topic. It also goes into any other topic whose keywords appear in its title, so a quantum machine-learning paper shows up under both.
  - `category: auto`: for broad sources such as Quanta or the Google Research blog. An item is kept only if its title or summary matches a topic's keywords.
- **Tune the topic keywords:** edit `categories.*.keywords`. Matching is on whole words and ignores case. All-caps acronyms like `AI` or `LLM` are the exception: they are case-sensitive.
- **Add a whole new topic:** add another entry under `categories`. It gets its own feed and tab automatically.
- **Volume:** change `max_items_per_source`, `max_items_per_feed` and `max_age_days`. arXiv lists hundreds of papers a day, so `max_items_per_source` stops it from drowning out everything else.
- **Schedule:** edit the `cron` line in `.github/workflows/build.yml`.

## How it works

```
feeds.yaml ─▶ fetch (parallel, per-source timeouts) ─▶ clean + categorise ─▶ de-duplicate ─▶ render
                                                             ▲
                     items.json from the last published build ┘  (so items don't vanish when a source is briefly down)
```

- `rssfeed/fetch.py` downloads every source in parallel. A failing source is logged and skipped. The build only fails if every source fails.
- `rssfeed/process.py` strips HTML and drops arXiv "replaced" announcements. It also removes items older than `max_age_days` and merges duplicates. For example, a paper cross-listed in `quant-ph` and `cs.LG` becomes a single item with both tags.
- `rssfeed/render.py` writes the RSS, JSON, OPML and HTML outputs.
