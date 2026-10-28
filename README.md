# QC_AI_ML-RSS-Feed — a daily QC + AI briefing

A personal daily briefing on **quantum computing** and **AI**, built and hosted entirely on GitHub.

Every morning (about 05:47 IST) a GitHub Action collects new research papers, industry news and lab blogs. It picks about 20 of the most relevant and explains each one in plain language, with links to read more. The result is a web page and an RSS feed.

- **Plain-language summaries.** Each pick gets 2–3 simple sentences plus "why it matters", written by an AI model through [GitHub Models](https://github.com/marketplace/models). It's free and needs no API key. If the model is unavailable, the original abstract is shown instead, labelled "Original summary".
- **Sections:**
  - Top 5 today
  - Quantum error correction
  - Industry (funding, launches, partnerships)
  - Quantum computing
  - AI in practice
  - AI advances
  - Everything else, as a collapsed list of titles and links
- **No repeats.** An item appears in exactly one edition. Past editions are kept in the archive.
- **Daily RSS.** `feed.xml` has one entry per day containing the whole edition, so your feed reader keeps track of what you've read.

## Read it

- Today's edition: https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/
- Archive: https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/archive.html
- RSS (add this to any feed reader): https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/feed.xml

## One-time setup

1. **Settings → Pages → Source:** choose **GitHub Actions**.
2. If `main` has branch protection, allow GitHub Actions to push to it. The workflow commits each edition back to the repo.
3. Merge this branch to `main`. The workflow runs on the merge and builds the first edition.
   - To try it first without using up today's items: **Actions → Daily briefing → Run workflow**, with **Dry run** ticked.
4. After the first run, open `status.json` on the site to see which sources were fetched. A source that fails is just skipped; fix or remove it in `feeds.yaml`.

## How it works

```
fetch sources ─▶ clean + dedupe ─▶ drop already-shown items (state/seen.json)
   ─▶ sort into sections + score ─▶ pick ~20 ─▶ summarise the picks (GitHub Models)
   ─▶ save editions/DATE.json + state/ (committed to the repo) ─▶ publish to GitHub Pages
```

| Path | What it is |
|---|---|
| `feeds.yaml` | Sources, sections, keywords and all settings |
| `rssfeed/fetch.py` | Downloads all sources in parallel; a failing source is skipped |
| `rssfeed/process.py` | Cleans text, merges duplicates (e.g. arXiv cross-listings), tags each item quantum or AI |
| `rssfeed/curate.py` | Puts each item in a section, scores it and picks the edition |
| `rssfeed/summarize.py` | Plain-language summaries via GitHub Models, with fallback and caching |
| `rssfeed/state.py` | `state/seen.json`, `state/summaries.json`, `editions/*.json` |
| `rssfeed/render.py` | Today's page, archive pages, `feed.xml`, `sources.opml`, `status.json` |
| `.github/workflows/daily.yml` | The daily schedule, the commit-back step and the Pages deploy |

### How items are chosen

Each item goes into the **first section** in `feeds.yaml` that fits its topic (quantum or AI), its kind (paper, news or blog) and its keywords. A source can set a default section, e.g. Simon Willison's blog goes to "AI in practice". The score adds up these parts:

- the section's `weight` (quantum error correction is highest)
- the source's `weight` (lab blogs and good news sites rank above raw arXiv listings)
- keyword hits for its topic and section, capped
- breakthrough language ("first", "record", "demonstrates", "milestone"…)
- being listed by more than one source
- recency

The Top 5 takes the highest scores, at most 2 per section. Each section then takes its `picks`. No source gets more than 3 curated items. Everything else new goes into the collapsed list.

arXiv doesn't post new papers on Friday and Saturday nights (US time), so weekend editions are mostly news and blogs.

## Customising

All of this is in `feeds.yaml`:

- **Add a source:** add a `name`, `url`, `kind` (paper/news/blog) and `topic` (quantum/ai/auto). `auto` keeps only items that match a topic's keywords.
- **Change what you see:** edit a section's `keywords`, `weight` or `picks`, or add a new section.
- **More or fewer items:** `edition.top_picks`, each section's `picks`, `settings.max_items_per_source`.
- **Summaries:** `summaries.model` (any GitHub Models chat model), or `enabled: false` to use abstracts only.
- **Time:** `settings.timezone` and the `cron` line in `.github/workflows/daily.yml`.

## Run locally

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
python -m rssfeed -v --dry-run --no-ai     # builds ./public without saving anything
```

To get AI summaries locally, set `GITHUB_TOKEN` to a personal access token that has the `models` permission.

Other options:

- `--rebuild-today` replaces today's edition.
- Without `--dry-run`, the edition is saved to `editions/` and `state/`.
