import json
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from rssfeed import __main__ as cli
from rssfeed import jobboards
from rssfeed import opportunities as opps
from rssfeed.config import load_config
from rssfeed.models import Item

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 10, 28, 0, 30, tzinfo=timezone.utc)
TODAY = "2026-10-28"
TOMORROW = "2026-10-29"


@pytest.fixture
def config():
    return load_config(FIXTURES / "feeds.yaml")


@pytest.fixture
def opp_cfg():
    return opps.load_opportunity_config(FIXTURES / "opportunities.yaml")


# --- detection ---

@pytest.mark.parametrize("title,expected", [
    ("PhD position in quantum error correction", "phd"),
    ("Quantum Error Correction Intern (Summer 2027)", "internship"),
    ("Postdoctoral researcher, fault-tolerant architectures", "academic"),
    ("Senior QEC Decoder Engineer", "job"),
    ("QEC27: International Conference on Quantum Error Correction", "event"),
    ("Microgrants for open-source quantum software", "grant"),
])
def test_detect_type(title, expected):
    assert opps.detect_type(title) == expected


def test_detect_deadline():
    today = date(2026, 10, 28)
    assert opps.detect_deadline("Application deadline: 15 November 2026.", today) == "2026-11-15"
    assert opps.detect_deadline("Please apply by December 1st, 2026", today) == "2026-12-01"
    assert opps.detect_deadline("Closing date 2027-01-31", today) == "2027-01-31"
    assert opps.detect_deadline("Deadline 31.01.2027", today) == "2027-01-31"
    assert opps.detect_deadline("Deadline: 1 March 2020", today) == ""        # in the past
    assert opps.detect_deadline("Founded on 1 March 2027", today) == ""       # no deadline cue


def test_next_window():
    assert opps.next_window(["04-15", "10-15"], date(2026, 10, 28)) == "2027-04-15"
    assert opps.next_window(["04-15", "10-15"], date(2026, 5, 1)) == "2026-10-15"
    assert opps.next_window([], date(2026, 5, 1)) == ""


def test_build_flags(config, opp_cfg):
    o = opps.build("PhD position: quantum error correction", "https://x.example/p?utm_source=a", "Board",
                   "Fully funded, located at QuTech in Delft. Deadline: 1 December 2026.", TODAY, config, opp_cfg)
    assert (o.type, o.qec, o.country, o.paid, o.deadline) == ("phd", True, "Netherlands", True, "2026-12-01")
    assert o.id == "https://x.example/p"
    assert opps.build("Unpaid quantum internship", "https://x.example/u", "Board", "", TODAY, config, opp_cfg) is None


def test_road_to_phd():
    r = opps.road_to_phd("2028-01", date(2026, 10, 28))
    assert r["window_open"] == date(2027, 4, 1) and r["window_close"] == date(2027, 10, 1)
    assert r["months_to_open"] == 6


# --- job boards and pages ---

def test_extract_links():
    html = """<nav><a href="/positions/all">All quantum positions overview</a></nav>
      <a href="/position/123">PhD in quantum error correction, ETH Zurich</a>
      <a href="/position/123">PhD in quantum error correction, ETH Zurich</a>
      <a href="https://other.example/position/9">Postdoc on fault-tolerant gates</a>
      <a href="/position/1">Short</a><a href="mailto:x@y.z">mail us about the position</a>"""
    links = jobboards.extract_links(html, "https://board.example/positions", "/position/")
    assert [l["link"] for l in links] == ["https://board.example/position/123", "https://other.example/position/9"]


def test_page_fingerprint_ignores_noise():
    a = "<p>Welcome visitor 81723</p><p>Applications open 1 March 2027.</p><script>var t=1</script>"
    b = "<p>Welcome visitor 99999</p><p>Applications open 1 March 2027.</p><script>var t=2</script>"
    c = "<p>Welcome visitor 81723</p><p>Applications are now closed.</p>"
    assert jobboards.page_fingerprint(a)[0] == jobboards.page_fingerprint(b)[0]
    assert jobboards.page_fingerprint(a)[0] != jobboards.page_fingerprint(c)[0]


def test_adapters_parse(monkeypatch, config):
    payloads = {
        "boards-api.greenhouse.io": {"jobs": [{"title": "QEC Scientist", "absolute_url": "https://g/1",
                                               "location": {"name": "Cambridge, UK"}, "content": "&lt;p&gt;Decoders&lt;/p&gt;"}]},
        "api.lever.co": [{"text": "Quantum Intern", "hostedUrl": "https://l/1", "categories": {"location": "Remote"},
                          "workplaceType": "remote", "descriptionPlain": "Stipend provided"}],
        "api.ashbyhq.com": {"jobs": [{"title": "Theorist", "jobUrl": "https://a/1", "location": "Zurich",
                                      "isRemote": False, "descriptionPlain": "QEC"}]},
    }

    class Resp:
        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

    monkeypatch.setattr(jobboards, "_get", lambda url, settings: Resp(next(v for k, v in payloads.items() if k in url)))
    s = config.settings
    assert jobboards._greenhouse("x", s)[0] == {"title": "QEC Scientist", "link": "https://g/1",
                                                "location": "Cambridge, UK", "text": "Decoders"}
    assert jobboards._lever("x", s)[0]["remote"] is True
    assert jobboards._ashby("x", s)[0]["location"] == "Zurich"


def test_company_board_discovery(monkeypatch, config):
    calls = []

    def fake(platform):
        def adapter(slug, settings):
            calls.append(f"{platform}:{slug}")
            if platform == "lever" and slug == "qe-corp":
                return [{"title": "QEC Intern", "link": "https://l/1", "text": ""}]
            raise RuntimeError("404")
        return adapter

    monkeypatch.setattr(jobboards, "ADAPTERS", {p: fake(p) for p in jobboards.PLATFORMS})
    jobs, board = jobboards.fetch_company("QECorp", ["qecorp", "qe-corp"], None, config.settings)
    assert board == "lever:qe-corp" and len(jobs) == 1
    calls.clear()
    jobboards.fetch_company("QECorp", ["qecorp", "qe-corp"], "lever:qe-corp", config.settings)
    assert calls == ["lever:qe-corp"]                       # remembered board is tried first
    with pytest.raises(LookupError):
        jobboards.fetch_company("Nobody", ["nobody"], None, config.settings)


# --- tracker over several days ---

DAY1_JOBS = [
    {"title": "Quantum Error Correction Research Scientist", "link": "https://jobs.example/1",
     "location": "Delft, Netherlands", "text": "Work on surface code decoders. Competitive salary."},
    {"title": "Head of Sales EMEA", "link": "https://jobs.example/2", "location": "London", "text": "Sell things."},
    {"title": "Quantum Hardware Intern", "link": "https://jobs.example/3", "location": "Remote",
     "remote": True, "text": "Monthly stipend. Apply by 15 December 2026."},
]
BOARD_LINKS = [{"title": "PhD position in quantum error correction at ETH Zurich", "link": "https://board.example/position/7",
                "text": ""}]


def patch_sources(monkeypatch, jobs=DAY1_JOBS, board_ok=True, fingerprint="A"):
    def fetch_company(name, slugs, known, settings):
        if name == "DownCorp":
            raise LookupError("no job board found")
        return [dict(j) for j in jobs], "greenhouse:qecorp"

    def fetch_board(url, settings, href_contains=""):
        if not board_ok:
            raise RuntimeError("503")
        return [dict(b) for b in BOARD_LINKS]

    monkeypatch.setattr(opps, "fetch_company", fetch_company)
    monkeypatch.setattr(opps, "fetch_board", fetch_board)
    monkeypatch.setattr(opps, "fetch_watch", lambda url, settings: (fingerprint, "page text"))


def update(config, opp_cfg, tracker, today):
    postings, boards, statuses, pages = opps.collect(config, opp_cfg, tracker.boards, today)
    tracker.boards.update(boards)
    ok = {s.name for s in statuses if not s.error and s.kind != "watch"}
    tracker.update(postings, opps.watched_programs(opp_cfg, config, today), ok, pages, opp_cfg, today)
    return statuses


def test_tracker_lifecycle(monkeypatch, config, opp_cfg):
    tracker = opps.Tracker()
    patch_sources(monkeypatch)
    statuses = update(config, opp_cfg, tracker, TODAY)
    titles = {o.title: o for o in tracker.items.values()}

    assert "Head of Sales EMEA — QECorp" not in titles                  # not a research/QEC role
    qec_job = titles["Quantum Error Correction Research Scientist — QECorp"]
    assert (qec_job.qec, qec_job.country, qec_job.paid) == (True, "Netherlands", True)
    intern = titles["Quantum Hardware Intern — QECorp"]
    assert (intern.type, intern.remote, intern.deadline, intern.qec) == ("internship", True, "2026-12-15", False)
    phd = titles["PhD position in quantum error correction at ETH Zurich"]
    assert (phd.type, phd.country, phd.qec) == ("phd", "Switzerland", True)
    oist = titles["OIST Research Internship (Japan)"]
    assert oist.program and oist.deadline == "2027-04-15" and not oist.updated
    assert tracker.boards == {"QECorp": "greenhouse:qecorp"}
    assert {s.name: bool(s.error) for s in statuses}["DownCorp"] is True

    # Ranking: dated items first, soonest deadline first.
    ranked = tracker.open_items(opp_cfg.target_countries)
    assert [o.title for o in ranked[:2]] == ["Quantum Hardware Intern — QECorp", "OIST Research Internship (Japan)"]

    # Next day: the intern posting is gone from the board, the board page is down,
    # and the OIST page changed.
    patch_sources(monkeypatch, jobs=DAY1_JOBS[:2], board_ok=False, fingerprint="B")
    update(config, opp_cfg, tracker, TOMORROW)
    titles = {o.title: o for o in tracker.items.values()}
    assert "Quantum Hardware Intern — QECorp" not in titles               # removed from a board that worked
    assert "PhD position in quantum error correction at ETH Zurich" in titles  # its board failed: kept
    assert titles["OIST Research Internship (Japan)"].updated == TOMORROW
    assert titles["Quantum Error Correction Research Scientist — QECorp"].first_seen == TODAY

    # Expiry: past deadlines and stale undated postings drop off.
    phd_key = next(k for k, o in tracker.items.items() if o.type == "phd")
    tracker.items[phd_key].first_seen = "2026-08-01"
    patch_sources(monkeypatch, jobs=DAY1_JOBS[:2], board_ok=False, fingerprint="B")
    update(config, opp_cfg, tracker, TOMORROW)
    assert all(o.type != "phd" for o in tracker.items.values())


def test_announce_once(monkeypatch, config, opp_cfg):
    tracker = opps.Tracker()
    patch_sources(monkeypatch)
    update(config, opp_cfg, tracker, TODAY)
    first = tracker.announce(TODAY, opp_cfg.target_countries)
    assert len(first) == len(tracker.items)
    assert tracker.announce(TODAY, opp_cfg.target_countries) == []
    patch_sources(monkeypatch, fingerprint="B")                          # OIST page changes
    update(config, opp_cfg, tracker, TOMORROW)
    assert [o.title for o in tracker.announce(TOMORROW, [])] == ["OIST Research Internship (Japan)"]


def test_from_news(config, opp_cfg):
    item = Item(id="n", title="QuTech opens five PhD positions in quantum error correction", link="https://n.example",
                kind="news", topic="quantum", published=NOW, text="Applications close 30 November 2026.",
                sources=["Quantum News"])
    paper = Item(id="p", title="PhD positions are scarce", link="https://p.example", kind="paper", topic="quantum",
                 published=NOW, sources=["arXiv quant-ph"])
    found = opps.from_news([item, paper], config, opp_cfg, TODAY)
    assert len(found) == 1 and found[0].type == "phd" and found[0].deadline == "2026-11-30"


def test_enrich(monkeypatch, config, opp_cfg):
    import rssfeed.summarize as summ
    o = opps.build("Quantum Intern", "https://x/1", "QECorp", "A long posting text.", TODAY, config, opp_cfg)

    def fake_chat(system, user, settings, token, timeout=60):
        assert user["items"][0]["title"] == "Quantum Intern"
        return {"items": [{"id": "0", "summary": "A paid summer internship.", "deadline": "2027-01-10",
                           "country": "Canada", "paid": True, "eligibility": "Master's students"}]}

    monkeypatch.setattr(summ, "chat_json", fake_chat)
    assert opps.enrich([o], config.summaries, "tok", TODAY) == 1
    assert (o.summary, o.deadline, o.country, o.paid, o.eligibility) == (
        "A paid summer internship.", "2027-01-10", "Canada", True, "Master's students")


# --- end to end ---

def fake_fetch(sources, settings):
    from rssfeed.fetch import FetchResult, parse_feed
    names = {"arXiv quant-ph": "arxiv_quant_ph.xml", "arXiv cs.LG": "arxiv_cs_lg.xml", "Magazine": "magazine_atom.xml",
             "Quantum News": "quantum_news.xml", "AI Blog": "ai_blog.xml"}
    return [FetchResult(s, parse_feed((FIXTURES / names[s.name]).read_bytes())) for s in sources]


def run(tmp_path, now=NOW, *extra):
    return cli.main(["--config", str(FIXTURES / "feeds.yaml"), "--opportunities", str(FIXTURES / "opportunities.yaml"),
                     "--root", str(tmp_path), "--out", str(tmp_path / "public"), "--no-ai", *extra], now=now)


def test_site_with_opportunities(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "fetch_all", fake_fetch)
    patch_sources(monkeypatch)
    out = tmp_path / "public"
    assert run(tmp_path) == 0

    edition = json.loads((tmp_path / "editions" / f"{TODAY}.json").read_text())
    assert len(edition["opportunities"]) == 3 and edition["opportunities_more"] == 1   # max_in_edition: 3
    state = json.loads((tmp_path / "state" / "opportunities.json").read_text())
    assert len(state["items"]) == 4 and state["boards"] == {"QECorp": "greenhouse:qecorp"}

    index = (out / "index.html").read_text()
    assert 'id="opportunities"' in index and "+ 1 more on the tracker" in index
    tracker = (out / "opportunities.html").read_text()
    assert "Road to a January 2028 PhD" in tracker and "April 2027 – October 2027" in tracker
    assert tracker.count('class="card opp"') == 4 and "{{" not in tracker
    assert 'href="opportunities.html">Opportunities' in tracker
    feed = ET.parse(out / "opportunities.xml").getroot()
    assert len(feed.findall("./channel/item")) == 4
    assert "QEC opportunities" in ET.parse(out / "feed.xml").getroot().find("./channel/item/description").text
    status = json.loads((out / "status.json").read_text())
    assert {s["name"]: s["error"] is not None for s in status["opportunity_sources"]}["DownCorp"]

    # Same-day re-run: tracker updated, nothing announced twice.
    assert run(tmp_path) == 0
    # Next day: only the changed OIST page is announced.
    patch_sources(monkeypatch, fingerprint="B")
    assert run(tmp_path, NOW + timedelta(days=1)) == 0
    day2 = json.loads((tmp_path / "editions" / f"{TOMORROW}.json").read_text())
    assert [o["title"] for o in day2["opportunities"]] == ["OIST Research Internship (Japan)"]


def test_dry_run_saves_no_tracker(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "fetch_all", fake_fetch)
    patch_sources(monkeypatch)
    assert run(tmp_path, NOW, "--dry-run") == 0
    assert not (tmp_path / "state").exists()
    assert (tmp_path / "public" / "opportunities.html").exists()
