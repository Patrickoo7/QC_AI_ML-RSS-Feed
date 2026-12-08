# QC_AI_ML-RSS-Feed — a daily QC + AI briefing

A personal daily briefing on **quantum computing** and **AI**, built and hosted entirely on GitHub.

Every morning a GitHub Action collects new research papers, industry news and lab blogs. It picks about 20 of the most relevant and explains each one in plain language, with links to read more. The result is a web page and an RSS feed.

- **Plain-language summaries.** Each pick gets 2–3 simple sentences plus "why it matters", written by an AI model: Google's **Gemini** free tier first, with **OpenRouter's free models** as a fallback. Both need a free API key (see setup). If no provider answers, the original abstract is shown instead, labelled "Original summary".
- **Sections:**
  - Top 5 today
  - Quantum error correction: the top picks in full, then **every other QEC paper and news item of the day**, each with a one-line plain-language summary
  - Industry (funding, launches, partnerships)
  - Quantum computing
  - AI in practice
  - AI advances
  - Everything else, as a collapsed list of titles and links
- **No repeats.** An item appears in exactly one edition. Past editions are kept in the archive.
- **Daily RSS.** `feed.xml` has one entry per day containing the whole edition, so your feed reader keeps track of what you've read.

## QEC weekly digest

Every Sunday, `qec-weekly.html` (RSS: `qec-weekly.xml`) collects **all** quantum error correction papers and news of the past week:
- **What's included:** everything in the QEC section of the week's editions, plus an arXiv search by submission date. So papers that never reached an edition (a failed run, a busy day) still show up.
- **How it's organised:** grouped by theme, each item with a one-line summary, plus a short "this week in brief" overview:
  - decoders
  - codes
  - fault-tolerant architecture
  - experiments and hardware
  - theory, noise and thresholds
- **Where to find it:** the Sunday edition links to it, and past digests are listed on the Archive page.

Themes, keywords and the arXiv search are set under `digest:` in `feeds.yaml`.

**Catch-up for a past period:**
1. Go to **Actions → Daily briefing → Run workflow**.
2. Fill in **qec_digest_range**, e.g. `2026-11-06..2026-11-19` (at most about two months).

It builds a one-off digest for those dates from arXiv.

## QEC opportunities tracker

`opportunities.html` keeps track of quantum error correction opportunities: PhD places, research internships, industry jobs, academic posts, events and grants. It's built around starting a QEC PhD in early 2028, preferably in the Netherlands, Switzerland or nearby.

- **Where opportunities come from** (all set in [`opportunities.yaml`](opportunities.yaml)):
  - **Listing pages**: TU Delft careers and the Quantum Flagship jobs board. Links that look like postings are picked up.
  - **The job boards of 22 quantum companies** (Riverlane, Quantinuum, QuEra, IQM, Pasqal, Xanadu, Alice & Bob…). Each company's board is set in `opportunities.yaml`.
    - **Supported platforms:** Greenhouse, Lever (US and EU), Ashby, Workable, Recruitee, SmartRecruiters, Personio, Breezy, Teamtailor, Pinpoint and HiBob. Companies listing jobs only on their own site are read from their careers page.
    - **If a board moves:** the run looks at the company's careers page for the new one and logs a warning.
    - **What's kept:** only QEC roles and research, student or internship roles.
    - **Not tracked:** Quantum Machines (its careers site blocks automated access).
  - **A watchlist of recurring programs that have no feed** (OIST internship, Swiss Government Excellence Scholarships, IMPRS Munich, QuTech, Unitary Foundation grants…). Each page is checked daily and flagged **Page updated** when its application details change.
  - **Opportunity-like items in the daily news**, e.g. "… opens PhD positions in QEC".
- **What each opportunity is tagged with:**
  - type
  - **QEC** (QEC keywords) or **Related** (quantum computing generally)
  - country or **Remote**
  - **Paid**, when a salary, stipend or funding is mentioned (unpaid posts are dropped)
  - its deadline, when one can be found
- **What the tracker shows:**
  - Opportunities sorted by deadline, with filters for type, QEC only and target-country PhDs.
  - A "Road to a PhD" panel with the estimated application window and the next deadlines.
  - **Interested / Applied / Hide** marks, saved in your browser. Use **Export / Import marks** to move them between devices.
- **For me** (`for-me.html`, RSS `for-me.xml`): only the opportunities that fit your plans, grouped as PhD positions, research internships, QEC roles, and programs/scholarships/events. Each has a **For you** badge saying why it fits:
  - QEC PhDs anywhere
  - PhDs close to QEC (quantum computing, qubits, quantum control…) in your target countries
  - research internships anywhere
  - QEC roles and events
  - everything on your watchlist

  Each one stays, with the date it was first listed and its deadline, until the deadline passes or it disappears from its board. The "Road to a PhD" panel is on this page.
- **What's new:** new opportunities appear in each daily edition (ones that fit you first), and in their own feed: `opportunities.xml`.
- **When opportunities drop off:** when their deadline passes, or when they disappear from their board. A posting with no deadline that nobody has re-listed for 60 days also drops off.

## Reading and listening

On the daily edition page:
- **📖 Read here** opens the full article inside the briefing, without ads or menus. It's fetched only when you tap, through [Jina Reader](https://jina.ai/reader/) (free, no account), and never stored. arXiv papers open in their HTML version. Paywalled or blocked sites fall back to the briefing's summary, with an "Open original" button. If Jina stops working for you, set up the free Cloudflare Worker in [`worker/`](worker/README.md).
- **🔊 Listen** reads one story aloud. In the reader, Listen reads the whole article and highlights each paragraph as it goes.
- **▶ Play today's briefing** (the bar at the bottom) plays this morning's **recorded briefing**: an MP3 of every pick in order (title, summary and "why it matters"), the other QEC papers' one-liners, and the new QEC opportunities.
  - ⏮ ⏭ jump between stories, and the story being read is highlighted.
  - It keeps playing with the screen locked, with lock-screen controls.
  - In **⚙** you can switch to **Live voice** (read on your device, as before), download the MP3, or copy the podcast feed.
- **⚙ Voice settings:**
  - **Device voice:** your phone's or computer's built-in voices. Free, instant and offline; the best voices are on iPhone/Mac and Edge's "Natural" voices.
  - **HD voice:** [Kokoro](https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX), an open-source neural voice that runs entirely on your device. It needs a one-time download of about 80 MB, and keeps playing with the screen locked.
  - You can also pick the voice and the speed (0.8–2×). Your choices are remembered in the browser.

## Listen as a podcast

Every morning, right after the text edition is out, GitHub reads it aloud with [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M), an open-source neural voice. That takes about 5 minutes; the MP3 is usually on the site by about 05:40 IST.

- **Podcast feed:** `https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/podcast.xml`.
  - **Apple Podcasts:** Library → ⋯ → *Follow a Show by URL*.
  - **Pocket Casts / AntennaPod:** *Add podcast by URL*.
  - Turn on automatic downloads, and the episode is on your phone before you wake up.
- **What's in the feed:** the last 7 days. Every episode is also kept for 30 days as an asset of the `daily-audio` release in this repo.
- **Private:** the feed tells podcast directories not to list it.
- **Settings:** voice, speed and how many days to keep are under `audio:` in `feeds.yaml`.
- **If something goes wrong:** the text edition never waits for the audio, and a failed audio step leaves the text edition untouched.

## Read it

- Today's edition: https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/
- Archive: https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/archive.html
- RSS (add this to any feed reader): https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/feed.xml
- For me: https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/for-me.html (RSS: `for-me.xml`)
- QEC opportunities: https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/opportunities.html (RSS: `opportunities.xml`)
- QEC weekly digest: https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/qec-weekly.html (RSS: `qec-weekly.xml`)
- Podcast (daily audio): https://patrickoo7.github.io/QC_AI_ML-RSS-Feed/podcast.xml

## One-time setup

1. **Settings → Pages → Source:** choose **GitHub Actions**.
2. If `main` has branch protection, allow GitHub Actions to push to it. The workflow commits each edition back to the repo.
3. Merge this branch to `main`. The workflow runs on the merge and builds the first edition.
   - To try it first without using up today's items: **Actions → Daily briefing → Run workflow**, with **Dry run** ticked.
4. After the first run, open `status.json` on the site to see which sources were fetched. A source that fails is just skipped; fix or remove it in `feeds.yaml`.

### Daily timer (cron-job.org)

GitHub's own scheduler often starts runs hours late, so a free external timer starts the daily run instead. A run started this way begins within seconds.

1. **Create a GitHub token that can only start this workflow.**
   - Go to GitHub **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
   - **Repository access:** *Only select repositories* → `QC_AI_ML-RSS-Feed`.
   - **Permissions → Repository permissions → Actions:** *Read and write*. Leave everything else as it is.
   - **Expiration:** the longest offered. Set yourself a reminder to renew it.
   - Copy the token (it starts with `github_pat_`).
2. **Create the job on [cron-job.org](https://cron-job.org)** (free account) with **Create cronjob**:
   - **URL:** `https://api.github.com/repos/Patrickoo7/QC_AI_ML-RSS-Feed/actions/workflows/daily.yml/dispatches`
   - **Schedule:** every day at **00:00 UTC** (= **05:30 IST**), so the edition is ready by about 05:35 IST.
   - **Advanced → Request method:** `POST`
   - **Advanced → Headers:**
     - `Authorization`: `Bearer <your token>`
     - `Accept`: `application/vnd.github+json`
     - `X-GitHub-Api-Version`: `2022-11-28`
   - **Advanced → Request body:** `{"ref":"main"}`
   - Turn on failure notifications, so you get an email if a run can't be started (e.g. the token expired).
3. **Test it:** use **Test run** on cron-job.org. It should return status **204**, and a new run should appear under **Actions → Daily briefing** within seconds.

arXiv publishes its nightly batch at about 05:30 IST during US summer time and 06:30 IST during US winter time. So in winter, a 05:30 run is before that night's papers, and they appear in the next morning's edition instead. Nothing is lost.

### Alerts (free, recommended)

If a morning's briefing isn't published, for any reason (a billing problem, GitHub Pages switched off, an expired token, the timer not firing), you get an email by about 05:50 IST.

1. Sign up at [healthchecks.io](https://healthchecks.io) (free).
2. **Add Check** and give it a name, e.g. "QC AI briefing". Under **Schedule**, choose **Cron**:
   - **Cron expression:** `0 0 * * *`
   - **Time zone:** UTC
   - **Grace time:** 20 minutes
3. Copy the check's ping URL (it starts with `https://hc-ping.com/`).
4. In this repo, go to **Settings → Secrets and variables → Actions → New repository secret** and add `HEALTHCHECK_URL` with the ping URL as its value.
5. Optional: under **Integrations** you can add Telegram, Signal, Slack or the mobile app. Email is on by default.

After each successful run the workflow pings the check. If a step fails, it reports the failure straight away. Without the secret, these steps are skipped.

Two more warnings need no setup:
- The front page shows a banner when today's edition is still missing at 05:45 IST, with a link to the runs.
- GitHub can email you when a run fails: **github.com/settings/notifications → Actions →** *Only notify for failed workflows*. This doesn't cover runs that never start (e.g. billing problems), which is why the health check is worth having.

### AI summary keys (free)

1. **Gemini (used first):** sign in at [Google AI Studio](https://aistudio.google.com/apikey) and click **Create API key**.
2. **OpenRouter (fallback):** sign up at [openrouter.ai](https://openrouter.ai), then **Keys → Create key**. No credits are needed for free models.
3. In this repo, go to **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `GEMINI_API_KEY`
   - `OPENROUTER_API_KEY`

Either key alone is enough. A daily run needs fewer than 10 requests, well within both free tiers. On free tiers the providers may use what you send to improve their models. Here that's only public papers and news.

## How it works

```
fetch sources ─▶ clean + dedupe ─▶ drop already-shown items (state/seen.json)
   ─▶ sort into sections + score ─▶ pick ~20 ─▶ summarise the picks (Gemini → OpenRouter)
   ─▶ save editions/DATE.json + state/ (committed to the repo) ─▶ publish to GitHub Pages
```

| Path | What it is |
|---|---|
| `feeds.yaml` | Sources, sections, keywords and all settings |
| `rssfeed/fetch.py` | Downloads all sources in parallel; a failing source is skipped |
| `rssfeed/process.py` | Cleans text, merges duplicates (e.g. arXiv cross-listings), tags each item quantum or AI |
| `rssfeed/curate.py` | Puts each item in a section, scores it and picks the edition |
| `rssfeed/summarize.py` | Plain-language summaries and one-liners via OpenAI-compatible APIs (Gemini, then OpenRouter), with retries, fallback and caching |
| `rssfeed/digest.py` | The weekly QEC digest: the week's QEC items plus an arXiv search, grouped by theme |
| `rssfeed/audio.py` | The daily audio briefing (Kokoro → MP3 with chapters) and `podcast.xml` |
| `rssfeed/state.py` | `state/seen.json`, `state/summaries.json`, `editions/*.json`, `digests/*.json` |
| `opportunities.yaml` | QEC opportunity sources: listing pages, companies, watched programs, target countries |
| `rssfeed/opportunities.py` | Opportunity detection (type, country, paid, deadline, QEC), the tracker, ranking |
| `rssfeed/jobboards.py` | Company job-board adapters, board detection from careers pages, listing-page link extraction, page change detection |
| `rssfeed/render_opps.py` | The tracker page, the edition section and `opportunities.xml` |
| `rssfeed/render.py` | Today's page, archive pages, `feed.xml`, `sources.opml`, `status.json` |
| `.github/workflows/daily.yml` | The daily run: build, commit-back, Pages deploy (from `main` only), the health-check ping, then the audio job and a second deploy with the MP3 |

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
- **Summaries:** `summaries.providers` lists the AI providers in the order they're tried. Each can pin a `model` or keep `auto`, which picks the newest model matching `prefer`. Set `enabled: false` to use abstracts only.
- **Time:** the daily run is started by cron-job.org (see **Daily timer** below); change the time there. The edition's date uses `settings.timezone`.

## Run locally

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
python -m rssfeed -v --dry-run --no-ai     # builds ./public without saving anything
```

To get AI summaries locally, set `GEMINI_API_KEY` and/or `OPENROUTER_API_KEY` in your environment.

Other options:

- `--rebuild-today` replaces today's edition.
- Without `--dry-run`, the edition is saved to `editions/` and `state/`.
