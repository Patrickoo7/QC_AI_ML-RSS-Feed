import json
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from rssfeed import __main__ as cli
from rssfeed import summarize as summarize_mod
from rssfeed.config import Keywords, load_config
from rssfeed.curate import build_edition
from rssfeed.fetch import FetchResult, parse_feed
from rssfeed.models import Item
from rssfeed.process import collect_items, normalize_link
from rssfeed.summarize import SummaryCache, summarize

FIXTURES = Path(__file__).parent / "fixtures"
CONFIG = FIXTURES / "feeds.yaml"
NOW = datetime(2026, 10, 28, 0, 30, tzinfo=timezone.utc)  # 06:00 IST on 28 Oct
FIXTURE_FOR = {
    "arXiv quant-ph": "arxiv_quant_ph.xml",
    "arXiv cs.LG": "arxiv_cs_lg.xml",
    "Magazine": "magazine_atom.xml",
    "Quantum News": "quantum_news.xml",
    "AI Blog": "ai_blog.xml",
}

QEC_TITLE = "Below-threshold surface code memory on a superconducting processor"
QML_TITLE = "Quantum machine learning with variational circuits"


def fake_fetch(sources, settings):
    return [FetchResult(s, parse_feed((FIXTURES / FIXTURE_FOR[s.name]).read_bytes())) for s in sources]


@pytest.fixture
def config():
    return load_config(CONFIG)


@pytest.fixture
def items(config):
    return collect_items(fake_fetch(config.sources, config.settings), config, NOW)


def by_title(items):
    return {i.title: i for i in items}


# --- matching and cleaning ---

def test_keywords():
    kw = Keywords(["AI", "LLM", "error correction", "Alice & Bob"])
    assert kw.matches("A new AI model")
    assert kw.matches("Benchmarking LLMs")            # plural
    assert kw.matches("Quantum error-correction? No: error correction.")
    assert kw.matches("Alice & Bob raises funds")
    assert not kw.matches("Ai Weiwei opens an exhibition")  # acronyms are case-sensitive
    assert not kw.matches("They said so")              # whole words only


def test_normalize_link():
    assert normalize_link("http://arxiv.org/abs/2610.05555v2") == "https://arxiv.org/abs/2610.05555"
    assert normalize_link("https://arxiv.org/pdf/2610.05555v1") == "https://arxiv.org/abs/2610.05555"
    assert normalize_link("https://www.Example.org/post/?utm_source=rss&id=3#top") == "https://example.org/post?id=3"


def test_collect_items(items):
    found = by_title(items)
    assert "An old paper, revised" not in found                  # arXiv replacement skipped
    assert "The Strange Life of Octopuses" not in found          # auto source, off-topic
    assert "A Decade-Old Article About Qubits" not in found      # older than max_age_days
    assert found[QEC_TITLE].text.startswith("We demonstrate a logical qubit")  # arXiv prefix stripped
    assert found[QML_TITLE].sources == ["arXiv quant-ph", "arXiv cs.LG"]       # cross-listing merged
    assert found["New Large Language Models Learn to Prove Theorems"].topic == "ai"
    assert found[QEC_TITLE].pdf_link == "https://arxiv.org/pdf/2610.01234"


# --- curation ---

def test_sections(config, items):
    edition = build_edition(items, set(), config, NOW)
    sections = {i.title: i.section for i in edition.all_items()}
    assert sections[QEC_TITLE] == "qec"
    assert sections["QuEra raises $230M Series B to scale neutral-atom machines"] == "industry"
    assert sections["Record 99.9% two-qubit gate fidelity on a photonic chip"] == "quantum"
    assert sections[QML_TITLE] == "quantum"
    assert sections["How we built an AI note-taker that doctors actually use"] == "ai_practice"
    assert sections["Notes on the latest open-weights LLM release"] == "ai_practice"  # source hint
    assert sections["Scaling laws for sparse mixture-of-experts"] == "ai"
    assert sections["New Large Language Models Learn to Prove Theorems"] == "ai"


def test_edition_picks(config, items):
    edition = build_edition(items, set(), config, NOW)
    assert edition.date == "2026-10-28"
    assert edition.top[0].title == QEC_TITLE                     # QEC is weighted highest
    assert len(edition.top) == 3
    assert len({i.section for i in edition.top}) == 3            # max_top_per_section: 1
    ids = [i.id for i in edition.all_items()]
    assert len(ids) == len(set(ids)) == len(items)               # every item exactly once
    for section in config.sections:
        assert len(edition.sections.get(section.id, [])) <= section.picks


def test_seen_items_are_skipped(config, items):
    seen = {i.id for i in items if i.title == QEC_TITLE}
    edition = build_edition(items, seen, config, NOW)
    assert QEC_TITLE not in by_title(edition.all_items())


def test_per_source_cap(config, items):
    config.settings.max_items_per_source = 1
    edition = build_edition(items, set(), config, NOW)
    sources = [i.sources[0] for i in edition.all_items()]
    assert len(sources) == len(set(sources))
    assert edition.hidden == len(edition.hidden_ids) == len(items) - len(sources)


# --- summaries ---

@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for key in ("FIRST_KEY", "SECOND_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)


class FakeResp:
    def __init__(self, status=200, data=None, text="", location=None):
        self.status_code, self.data, self.text = status, data, text
        self.is_redirect = location is not None
        self.headers = {"Location": location} if location else {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)

    def json(self):
        if self.data is None:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return self.data


def reply(items):
    return FakeResp(data={"choices": [{"message": {"content": "```json\n" + json.dumps({"items": items}) + "\n```"}}]})


class FakeAPI:
    """Fake HTTP layer: per-provider behaviour for chat calls, and a model list for the first provider."""

    def __init__(self, monkeypatch, first=None, second=None):
        self.calls = []
        self.handlers = {"first": first, "second": second}
        monkeypatch.setattr(summarize_mod.requests, "post", self.post)
        monkeypatch.setattr(summarize_mod.requests, "get", self.get)

    def get(self, url, **kw):
        return FakeResp(data={"data": [{"id": m} for m in (
            "models/gemini-2.5-flash", "models/gemini-2.5-flash-lite", "models/gemini-3.0-flash-lite-preview",
            "models/text-embedding-004")]})

    def post(self, url, **kw):
        name = "first" if "first.example" in url else "second"
        self.calls.append((name, kw["json"]["model"], kw["headers"]["Authorization"]))
        batch = json.loads(kw["json"]["messages"][1]["content"])["items"]
        handler = self.handlers[name]
        return handler(batch) if handler else reply([{"id": b["id"], "summary": f"{name}: {b['title']}", "why": "W"} for b in batch])


def test_summarize_success_and_cache(config, items, monkeypatch):
    monkeypatch.setenv("FIRST_KEY", "k1")
    api = FakeAPI(monkeypatch)
    picked, cache = items[:3], SummaryCache()
    assert summarize(picked, config.summaries, cache, "2026-10-28") == 3
    # batch_size 2; auto model = newest stable flash-lite (previews and embeddings skipped)
    assert api.calls == [("first", "gemini-2.5-flash-lite", "Bearer k1")] * 2
    assert picked[0].summary == f"first: {picked[0].title}" and picked[0].why == "W"

    for i in picked:
        i.summary = i.why = ""
    assert summarize(picked, config.summaries, cache, "2026-10-28") == 3
    assert len(api.calls) == 2                                   # served from cache


def test_summarize_without_keys(config, items, monkeypatch):
    api = FakeAPI(monkeypatch)
    assert summarize(items[:4], config.summaries, SummaryCache(), "2026-10-28") == 0
    assert api.calls == [] and all(not i.summary for i in items[:4])


def test_fallback_to_second_provider(config, items, monkeypatch):
    monkeypatch.setenv("FIRST_KEY", "k1")
    monkeypatch.setenv("SECOND_KEY", "k2")
    api = FakeAPI(monkeypatch, first=lambda batch: FakeResp(status=429))
    assert summarize(items[:4], config.summaries, SummaryCache(), "2026-10-28") == 4
    # First batch: first is rate-limited, second answers. Second batch goes straight to second.
    assert [c[0] for c in api.calls] == ["first", "second", "second"]
    assert api.calls[1][1:] == ("free-model:free", "Bearer k2")
    assert items[0].summary.startswith("second: ")


def test_bad_reply_retries_next_provider_but_keeps_first(config, items, monkeypatch):
    monkeypatch.setenv("FIRST_KEY", "k1")
    monkeypatch.setenv("SECOND_KEY", "k2")
    api = FakeAPI(monkeypatch, first=lambda batch: FakeResp(text="OK\r\n"))   # 200 but not JSON
    assert summarize(items[:4], config.summaries, SummaryCache(), "2026-10-28") == 4
    assert [c[0] for c in api.calls] == ["first", "second", "first", "second"]  # first isn't given up on


def test_all_providers_out(config, items, monkeypatch):
    monkeypatch.setenv("FIRST_KEY", "k1")
    monkeypatch.setenv("SECOND_KEY", "k2")
    api = FakeAPI(monkeypatch, first=lambda b: FakeResp(status=429), second=lambda b: FakeResp(status=401))
    assert summarize(items[:4], config.summaries, SummaryCache(), "2026-10-28") == 0
    assert [c[0] for c in api.calls] == ["first", "second"]     # then gives up instead of retrying


def test_unreadable_and_redirected_replies(config, monkeypatch):
    monkeypatch.setenv("FIRST_KEY", "k1")
    providers = summarize_mod.Providers(config.summaries)
    FakeAPI(monkeypatch, first=lambda b: FakeResp(text="OK\r\n"))
    with pytest.raises(ValueError, match="OK"):
        providers.chat_json("sys", {"items": [{"id": "0", "title": "t"}]})
    FakeAPI(monkeypatch, first=lambda b: FakeResp(status=301, location="https://elsewhere.example/"))
    with pytest.raises(ValueError, match="redirected"):
        providers.chat_json("sys", {"items": [{"id": "0", "title": "t"}]})


def test_brief_outage_gets_one_more_try(config, items, monkeypatch):
    monkeypatch.setenv("FIRST_KEY", "k1")
    monkeypatch.setenv("SECOND_KEY", "k2")
    waits = []
    monkeypatch.setattr(summarize_mod.time, "sleep", waits.append)
    answers = [FakeResp(status=503)]                     # Gemini overloaded once, then fine

    def first(batch):
        return answers.pop(0) if answers else reply([{"id": b["id"], "summary": "ok", "why": "w"} for b in batch])

    api = FakeAPI(monkeypatch, first=first)
    assert summarize(items[:4], config.summaries, SummaryCache(), "2026-10-28") == 4
    assert [c[0] for c in api.calls] == ["first", "first", "first"]   # retried, never needed "second"
    assert summarize_mod.RETRY_WAIT in waits


def test_retry_wait_rules():
    def err(status, headers=None, text=""):
        return requests.HTTPError(str(status), response=FakeResp(status=status, text=text) if headers is None
                                  else type("R", (), {"status_code": status, "headers": headers, "text": text})())

    assert summarize_mod.retry_wait(requests.Timeout("slow")) == summarize_mod.RETRY_WAIT
    assert summarize_mod.retry_wait(err(502)) == summarize_mod.RETRY_WAIT
    assert summarize_mod.retry_wait(err(429, {"Retry-After": "20"})) == 20
    assert summarize_mod.retry_wait(err(429, {"Retry-After": "3600"})) is None     # daily quota: move on
    assert summarize_mod.retry_wait(err(429, text='{"retryDelay": "17s"}')) == 17
    assert summarize_mod.retry_wait(err(429, text="Rate limit exceeded: free-models-per-min")) == 30
    assert summarize_mod.retry_wait(err(429, text="free-models-per-day")) is None
    assert summarize_mod.retry_wait(err(401)) is None


def test_pick_model():
    gemini = ["gemini-2.0-flash", "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.1-flash-lite-preview",
              "gemini-2.5-pro", "text-embedding-004"]
    assert summarize_mod.pick_model(gemini, ["flash-lite", "flash"], "gemini") == "gemini-2.5-flash-lite"
    assert summarize_mod.pick_model(gemini, ["ultra"], "gemini") is None
    openrouter = ["meta-llama/llama-3.3-70b-instruct:free", "meta-llama/llama-4-maverick:free",
                  "meta-llama/llama-4-maverick", "qwen/qwen3-32b:free", "qwen/qwen2.5-vl-72b-instruct:free"]
    assert summarize_mod.pick_model(openrouter, ["llama", "qwen"], ":free") == "meta-llama/llama-4-maverick:free"
    assert summarize_mod.pick_model(openrouter, ["qwen"], ":free") == "qwen/qwen3-32b:free"   # -vl skipped


# --- end to end ---

def run(tmp_path, *extra, now=NOW, opportunities="none.yaml"):
    return cli.main(["--config", str(CONFIG), "--root", str(tmp_path), "--out", str(tmp_path / "public"),
                     "--opportunities", str(FIXTURES / opportunities), "--no-ai", *extra], now=now)


def test_daily_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "fetch_all", fake_fetch)
    out = tmp_path / "public"

    assert run(tmp_path) == 0
    day1 = json.loads((tmp_path / "editions" / "2026-10-28.json").read_text())
    assert day1["top"][0]["title"] == QEC_TITLE
    seen = json.loads((tmp_path / "state" / "seen.json").read_text())
    assert len(seen) == 8 and set(seen.values()) == {"2026-10-28"}

    # Same day again: nothing new is saved.
    assert run(tmp_path) == 0
    assert len(list((tmp_path / "editions").glob("*.json"))) == 1

    # Next day, same feeds: everything was already shown, so the edition is empty.
    assert run(tmp_path, now=NOW + timedelta(days=1)) == 0
    day2 = json.loads((tmp_path / "editions" / "2026-10-29.json").read_text())
    assert not day2["top"] and not day2["sections"] and not day2["more"]

    feed = ET.parse(out / "feed.xml").getroot()
    assert [t.text for t in feed.findall("./channel/item/title")] == [
        "Briefing — Thursday, 29 October 2026", "Briefing — Wednesday, 28 October 2026"]
    assert QEC_TITLE in feed.findall("./channel/item/description")[1].text

    assert "Nothing new since the last edition" in (out / "index.html").read_text()
    archived = (out / "archive" / "2026-10-28.html").read_text()
    assert QEC_TITLE in archived and "29 Oct →" in archived and "{{" not in archived
    assert "Wednesday, 28 October 2026" in (out / "archive.html").read_text()
    assert ET.parse(out / "sources.opml").getroot().tag == "opml"
    assert json.loads((out / "status.json").read_text())["sources"][0]["error"] is None


def test_dry_run_and_rebuild(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "fetch_all", fake_fetch)
    assert run(tmp_path, "--dry-run") == 0
    assert not (tmp_path / "state").exists() and not (tmp_path / "editions").exists()
    assert QEC_TITLE in (tmp_path / "public" / "index.html").read_text()

    assert run(tmp_path) == 0
    assert run(tmp_path, "--rebuild-today") == 0                 # today's items are eligible again
    day = json.loads((tmp_path / "editions" / "2026-10-28.json").read_text())
    assert day["top"][0]["title"] == QEC_TITLE


def test_all_sources_failing(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "fetch_all", lambda sources, settings: [FetchResult(s, error="down") for s in sources])
    assert run(tmp_path) == 1
    assert not (tmp_path / "editions").exists()
    assert (tmp_path / "public" / "index.html").exists()


def test_parse_json_object():
    from rssfeed.summarize import parse_json_object
    assert parse_json_object('{"items": []}') == {"items": []}
    assert parse_json_object('```json\n{"items": [{"id": "0"}]}\n```') == {"items": [{"id": "0"}]}
    with pytest.raises(ValueError):
        parse_json_object("Sorry, I can't help with that.")


def test_qec_section_is_strict(config, items):
    from rssfeed.curate import classify
    from rssfeed.models import Item
    qkd = Item(id="x", title="Field test of entanglement-based key distribution", link="x", kind="paper",
               topic="quantum", published=NOW, text="We use error correction and privacy amplification. Fault-tolerant links.")
    one_hit = Item(id="y", title="A control line multiplexing framework", link="y", kind="paper",
                   topic="quantum", published=NOW, text="Towards fault-tolerant scalable machines.")
    two_hits = Item(id="z", title="Faster hardware", link="z", kind="paper", topic="quantum", published=NOW,
                    text="A new decoder for the surface code.")
    assert classify(qkd, config) == "quantum"
    assert classify(one_hit, config) == "quantum"
    assert classify(two_hits, config) == "qec"


def test_skip_titles(config):
    from rssfeed.process import entry_to_item
    source = config.sources[-1]
    source.skip_titles = ["Quoting "]
    entry = {"title": "Quoting someone about LLMs", "link": "https://example.com/q", "summary": "AI"}
    assert entry_to_item(entry, source, config, NOW) is None


def test_same_day_run_fills_missing_summaries(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "fetch_all", fake_fetch)
    base = ["--config", str(CONFIG), "--root", str(tmp_path), "--out", str(tmp_path / "public"),
            "--opportunities", str(FIXTURES / "none.yaml")]
    edition_file = tmp_path / "editions" / "2026-10-28.json"

    def picks():
        e = json.loads(edition_file.read_text())
        return e["top"] + [i for v in e["sections"].values() for i in v]

    api = FakeAPI(monkeypatch)
    assert cli.main(base, now=NOW) == 0                       # no keys: edition built without summaries
    assert api.calls == [] and not any(p["summary"] for p in picks())

    monkeypatch.setenv("FIRST_KEY", "k1")
    assert cli.main(base, now=NOW + timedelta(hours=2)) == 0  # later slot, same day: fills them in
    assert all(p["summary"].startswith("first: ") for p in picks())
    calls = len(api.calls)

    assert cli.main(base, now=NOW + timedelta(hours=4)) == 0  # nothing missing: no AI calls
    assert len(api.calls) == calls


def test_next_day_fills_yesterdays_missing_summaries(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "fetch_all", fake_fetch)
    base = ["--config", str(CONFIG), "--root", str(tmp_path), "--out", str(tmp_path / "public"),
            "--opportunities", str(FIXTURES / "none.yaml")]
    day1 = tmp_path / "editions" / "2026-10-28.json"

    api = FakeAPI(monkeypatch)
    assert cli.main(base, now=NOW) == 0                       # providers down: no summaries on day 1
    assert api.calls == []

    monkeypatch.setenv("FIRST_KEY", "k1")
    assert cli.main(base, now=NOW + timedelta(days=1)) == 0   # next morning: yesterday's gaps filled
    e = json.loads(day1.read_text())
    picks = e["top"] + [i for v in e["sections"].values() for i in v]
    assert picks and all(p["summary"].startswith("first: ") for p in picks)
    assert "first: " in (tmp_path / "public" / "archive" / "2026-10-28.html").read_text()


def test_reader_and_listen_on_edition_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "fetch_all", fake_fetch)
    assert run(tmp_path) == 0
    out = tmp_path / "public"
    index = (out / "index.html").read_text()
    # Every story card carries what the reader/TTS script needs, plus the two buttons.
    assert index.count('class="card story"') == index.count('data-act="read"') == index.count('data-act="listen"') > 0
    assert f'data-title="{QEC_TITLE}"' in index and 'data-url="https://arxiv.org/abs/2610.01234"' in index
    config = json.loads(index.split('<script id="briefing-config" type="application/json">')[1].split("</script>")[0])
    assert config["reader"]["services"] == ["https://r.jina.ai/"] and config["edition"]["date"] == "Wednesday, 28 October 2026"
    assert 'src="static/player.js"' in index
    archived = (out / "archive" / "2026-10-28.html").read_text()
    assert 'src="../static/player.js"' in archived and "briefing-config" in archived
    assert (out / "static" / "player.js").exists() and (out / "static" / "player.css").exists()

    # Only the front page asks the script to warn when the newest edition is out of date.
    assert config["edition"]["iso"] == "2026-10-28"
    assert config["freshness"] == {"timezone": "Asia/Kolkata", "ready_by": "05:45", "runs_url": ""}
    archived_config = json.loads(archived.split('type="application/json">')[1].split("</script>")[0])
    assert "freshness" not in archived_config


def test_player_config_cannot_break_out_of_script(config):
    from rssfeed.render import player_config
    config.reader.worker_url = "https://x.example/</script><script>alert(1)</script>"
    html = player_config(config)
    assert html.count("</script>") == 1


# --- fetching: retries and arXiv pacing ---

class FakeResponse:
    def __init__(self, status=200, content=b"", headers=None):
        self.status_code, self.content, self.headers = status, content, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            resp = requests.Response()
            resp.status_code = self.status_code
            raise requests.HTTPError(f"{self.status_code} error", response=resp)


def test_fetch_retries_rate_limits_and_server_errors(config, monkeypatch):
    from rssfeed import fetch as fetch_mod
    feed = (FIXTURES / "arxiv_quant_ph.xml").read_bytes()
    replies = [FakeResponse(429, headers={"Retry-After": "7"}), FakeResponse(503), FakeResponse(200, feed)]
    waits = []
    monkeypatch.setattr(fetch_mod.requests, "get", lambda url, **kw: replies.pop(0))
    monkeypatch.setattr(fetch_mod.time, "sleep", waits.append)

    result = fetch_mod.fetch_source(config.sources[0], config.settings)
    assert result.error is None and result.entries
    assert waits == [7, fetch_mod.RETRY_WAITS[1]]                # Retry-After wins, then the default wait

    replies[:] = [FakeResponse(429)] * 3                         # still refused after every retry
    result = fetch_mod.fetch_source(config.sources[0], config.settings)
    assert result.error and "429" in result.error

    replies[:] = [FakeResponse(404)]                             # not temporary: no retry
    waits.clear()
    assert fetch_mod.fetch_source(config.sources[0], config.settings).error and waits == []


def test_arxiv_api_sources_are_fetched_one_at_a_time(config, monkeypatch):
    from dataclasses import replace
    from rssfeed import fetch as fetch_mod
    api = "https://export.arxiv.org/api/query?search_query=cat:quant-ph"
    sources = [replace(config.sources[0], name="API one", url=api + "&a"), config.sources[1],
               replace(config.sources[0], name="API two", url=api + "&b")]
    calls, waits = [], []

    def fake_fetch_source(source, settings):
        calls.append(source.name)
        return FetchResult(source, ["entry"])

    monkeypatch.setattr(fetch_mod, "fetch_source", fake_fetch_source)
    monkeypatch.setattr(fetch_mod.time, "sleep", waits.append)
    results = fetch_mod.fetch_all(sources, config.settings)
    assert [r.source.name for r in results] == [s.name for s in sources]   # original order kept
    assert calls.index("API one") < calls.index("API two")
    assert waits == [fetch_mod.ARXIV_API_GAP]                    # a pause between the two API requests


# --- every QEC item, with one-line summaries ---

def qec_items(n, source="arXiv quant-ph"):
    from rssfeed.models import Item
    return [Item(id=f"https://arxiv.org/abs/2612.0{k:04d}", title=f"Surface code decoder number {k}",
                 link=f"https://arxiv.org/abs/2612.0{k:04d}", kind="paper", topic="quantum",
                 published=NOW - timedelta(hours=k), excerpt=f"We study logical qubit {k} under noise. More detail.",
                 text=f"We study logical qubit {k} under noise.", sources=[source]) for k in range(n)]


def test_qec_section_lists_every_item(config):
    from rssfeed.render import render_edition, render_feed_html
    qec = config.section("qec")
    qec.show_all, qec.more_title = True, "More QEC papers today"
    config.settings.max_items_per_source = 2           # would normally hide most of them
    edition = build_edition(qec_items(6), set(), config, NOW)
    listed = edition.more["qec"]
    assert edition.hidden == 0 and len(edition.picked()) + len(listed) == 6

    listed[0].brief = "A faster decoder for the surface code."
    html = render_edition(edition, config)
    assert f"More QEC papers today ({len(listed)})" in html
    assert html.count('class="story row"') == len(listed)
    assert 'data-summary="A faster decoder for the surface code."' in html
    assert "Everything else" not in html                      # QEC items aren't repeated down there
    feed = render_feed_html(edition, config)
    assert "More QEC papers today" in feed and "A faster decoder for the surface code." in feed


def test_summarize_brief(config, monkeypatch):
    from rssfeed.summarize import summarize_brief
    monkeypatch.setenv("FIRST_KEY", "k1")
    api = FakeAPI(monkeypatch, first=lambda batch: reply([{"id": b["id"], "brief": f"brief: {b['title']}"} for b in batch]))
    items = qec_items(3)
    items[0].summary = "Researchers built a decoder. It runs in real time."     # already summarised in full
    cache = SummaryCache()
    assert summarize_brief(items, config.summaries, cache, "2026-10-28") == 3
    assert items[0].brief == "Researchers built a decoder."                    # no request needed for it
    assert items[1].brief == f"brief: {items[1].title}" and len(api.calls) == 1
    fresh = qec_items(3)[1:]
    assert summarize_brief(fresh, config.summaries, cache, "2026-10-28") == 2  # from the cache
    assert len(api.calls) == 1 and fresh[0].brief == items[1].brief
    assert summarize_brief(qec_items(5)[3:], config.summaries, cache, "2026-10-28", max_requests=0) == 0


# --- weekly QEC digest ---

ARXIV_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry><id>http://arxiv.org/abs/2610.01234v1</id><published>2026-10-26T10:00:00Z</published>
    <title>Below-threshold surface code memory on a superconducting processor</title>
    <summary>We demonstrate a logical qubit whose error rate decreases as the code distance grows.</summary>
    <link href="http://arxiv.org/abs/2610.01234v1" rel="alternate" type="text/html"/></entry>
  <entry><id>http://arxiv.org/abs/2610.05555v2</id><published>2026-10-27T10:00:00Z</published>
    <title>Bivariate bicycle LDPC codes with fast decoders</title>
    <summary>Quantum error correction with qLDPC codes: a logical qubit memory with a fast decoder.</summary>
    <link href="http://arxiv.org/abs/2610.05555v2" rel="alternate" type="text/html"/></entry>
  <entry><id>http://arxiv.org/abs/2610.07777v1</id><published>2026-10-27T11:00:00Z</published>
    <title>Device-independent quantum key distribution with error correction</title>
    <summary>Error correction and privacy amplification for QKD; no logical qubit here, just error correction.</summary>
    <link href="http://arxiv.org/abs/2610.07777v1" rel="alternate" type="text/html"/></entry>
  <entry><id>http://arxiv.org/abs/2610.08888v1</id><published>2026-10-27T12:00:00Z</published>
    <title>Already covered last week</title>
    <summary>Quantum error correction with a logical qubit.</summary>
    <link href="http://arxiv.org/abs/2610.08888v1" rel="alternate" type="text/html"/></entry>
</feed>"""


def digest_config(config):
    from rssfeed.config import DigestSettings
    config.digest = DigestSettings(
        enabled=True, section="qec", arxiv_query="cat:quant-ph", other_theme="Other QEC work",
        themes=[{"name": "Decoders", "keywords": ["decoder"]}, {"name": "Codes", "keywords": ["surface code", "LDPC"]}])
    return config


class FakeProviders:
    """Answers the one-liner and overview prompts."""

    def __init__(self):
        self.prompts = []

    def available(self):
        return True

    def chat_json(self, system, user, timeout=60):
        self.prompts.append(system)
        if "overview" in system:
            return {"overview": "A busy week for decoders."}
        return {"items": [{"id": i["id"], "brief": f"brief: {i['title']}"} for i in user["items"]]}


def test_build_digest(config, items):
    from datetime import date
    from rssfeed import digest as digest_mod
    config = digest_config(config)
    edition = build_edition(items, set(), config, NOW)                    # holds the surface-code paper
    qec_pick = next(i for i in edition.picked() if i.section == "qec")
    qec_pick.summary = "Google ran a surface code memory below threshold. Errors fell with distance."
    old = digest_mod.Digest(id="2026-W43", start="2026-10-19", end="2026-10-25", generated=NOW,
                            groups=[("Other QEC work", [Item(id="https://arxiv.org/abs/2610.08888", title="x", link="x",
                                                             kind="paper", topic="quantum", published=NOW)])])
    providers = FakeProviders()
    built = digest_mod.build_digest(
        config, "2026-W44", date(2026, 10, 26), date(2026, 11, 1), [edition], [old], providers, SummaryCache(),
        "2026-11-01", NOW, fetch=lambda *a: parse_feed(ARXIV_ATOM.encode()))

    titles = {name: [i.title for i in items] for name, items in built.groups}
    assert titles == {"Decoders": ["Bivariate bicycle LDPC codes with fast decoders"],
                      "Codes": ["Below-threshold surface code memory on a superconducting processor"]}
    # The edition's copy wins over the arXiv duplicate, and keeps its first sentence as the one-liner.
    surface = titles["Codes"] and built.groups[1][1][0]
    assert surface.brief == "Google ran a surface code memory below threshold."
    assert built.groups[0][1][0].brief == "brief: Bivariate bicycle LDPC codes with fast decoders"
    assert built.groups[0][1][0].link == "https://arxiv.org/abs/2610.05555"   # canonical link, no version
    assert built.overview == "A busy week for decoders."
    assert not qec_pick.brief                                               # the edition itself isn't changed
    assert digest_mod.Digest.from_dict(json.loads(json.dumps(built.to_dict()))).items[0].title == built.items[0].title


def test_digest_range_and_week():
    from datetime import date
    from rssfeed import digest as digest_mod
    assert digest_mod.parse_range("2026-11-06..2026-11-19") == (date(2026, 11, 6), date(2026, 11, 19))
    for bad in ["2026-11-19..2026-11-06", "6 Nov to 19 Nov", "2026-01-01..2026-12-31"]:
        with pytest.raises(ValueError):
            digest_mod.parse_range(bad)
    assert digest_mod.week_id(date(2026, 11, 1)) == "2026-W44"


def test_sunday_run_publishes_the_weekly_digest(tmp_path, monkeypatch):
    from rssfeed import digest as digest_mod
    monkeypatch.setattr(cli, "fetch_all", fake_fetch)
    monkeypatch.setattr(digest_mod, "fetch_arxiv", lambda *a: parse_feed(ARXIV_ATOM.encode()))
    cfg_text = CONFIG.read_text() + """
digest:
  enabled: true
  section: qec
  arxiv_query: "cat:quant-ph"
  themes: [{name: Decoders, keywords: [decoder]}]
  other_theme: Other QEC work
"""
    cfg = tmp_path / "feeds.yaml"
    cfg.write_text(cfg_text)
    base = ["--config", str(cfg), "--root", str(tmp_path), "--out", str(tmp_path / "public"),
            "--opportunities", str(FIXTURES / "none.yaml"), "--no-ai"]

    assert cli.main(base, now=NOW) == 0                                     # Wednesday: no digest
    assert not list((tmp_path / "digests").glob("*.json")) if (tmp_path / "digests").exists() else True
    assert "first digest comes out on Sunday" in (tmp_path / "public" / "qec-weekly.html").read_text()

    sunday = datetime(2026, 11, 1, 0, 30, tzinfo=timezone.utc)
    assert cli.main(base, now=sunday) == 0
    saved = json.loads((tmp_path / "digests" / "2026-W44.json").read_text())
    names = [g["name"] for g in saved["groups"]]
    assert names == ["Decoders", "Other QEC work"]
    assert json.loads((tmp_path / "editions" / "2026-11-01.json").read_text())["digest"] == "2026-W44"
    out = tmp_path / "public"
    assert 'class="digest-card"' in (out / "index.html").read_text()
    page = (out / "digest" / "2026-W44.html").read_text()
    assert "QEC weekly: 26 October – 1 November 2026" in page and 'class="story row"' in page
    assert "Play this digest" in page
    assert [t.text for t in ET.parse(out / "qec-weekly.xml").getroot().findall("./channel/item/title")] == [
        "QEC weekly: 26 October – 1 November 2026"]
    assert "digest/2026-W44.html" in (out / "archive.html").read_text()

    # Catch-up for a past range; the weekly digest isn't rebuilt on a same-day re-run.
    assert cli.main(base + ["--qec-digest-range", "2026-10-12..2026-10-25"], now=sunday) == 0
    catch_up = json.loads((tmp_path / "digests" / "2026-10-12_2026-10-25.json").read_text())
    assert catch_up["groups"] == []                       # everything in range was already in 2026-W44
    assert cli.main(base + ["--qec-digest-range", "nonsense"], now=sunday) == 0   # a bad range doesn't break the run


def test_catch_up_digest_gets_more_room(config):
    from datetime import date
    from rssfeed import digest as digest_mod
    config = digest_config(config)
    asked = []

    def fetch(query, first, last, settings, max_papers):
        asked.append((first, last, max_papers))
        return []

    digest_mod.build_digest(config, "x", date(2026, 11, 6), date(2026, 11, 19), [], [], FakeProviders(),
                            SummaryCache(), "2026-12-08", NOW, fetch=fetch)
    assert asked == [(date(2026, 11, 4), date(2026, 11, 19), 2 * config.digest.max_papers)]   # two weeks


def test_digest_themes_pick_the_best_match(config):
    from rssfeed import digest as digest_mod
    config = digest_config(config)
    paper = Item(id="p", title="A new result", link="p", kind="paper", topic="quantum", published=NOW,
                 text="We use a decoder. The surface code and LDPC codes and a surface code again.")
    assert digest_mod.theme_of(paper, config) == "Codes"          # 3 hits for Codes beat 1 for Decoders
    paper.text = "Nothing thematic here."
    assert digest_mod.theme_of(paper, config) == "Other QEC work"
