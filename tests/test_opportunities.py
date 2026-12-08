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
    def fetch_company(name, slugs, known, settings, **kw):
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
    assert tracker.boards == {"QECorp": "greenhouse:qecorp", "DownCorp": f"none:{TODAY}"}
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

    # Expiry: undated postings that nobody has re-listed for expiry_days drop off.
    phd_key = next(k for k, o in tracker.items.items() if o.type == "phd")
    tracker.items[phd_key].last_seen = "2026-08-01"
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


def test_watched_programs_are_not_announced_again(monkeypatch, config, opp_cfg):
    """A watched program appears in one edition, then again only when its page changes."""
    patch_sources(monkeypatch)
    tracker = opps.Tracker()
    update(config, opp_cfg, tracker, TODAY)
    assert "OIST Research Internship (Japan)" in [o.title for o in tracker.announce(TODAY, [])]

    tracker = opps.Tracker(tracker.to_dict())                             # saved and reloaded overnight
    update(config, opp_cfg, tracker, TOMORROW)
    assert tracker.announce(TOMORROW, []) == []                           # same page: not "new" again
    oist = next(o for o in tracker.items.values() if o.program)
    assert (oist.announced, oist.first_seen) == (TODAY, TODAY)

    tracker = opps.Tracker(tracker.to_dict())
    patch_sources(monkeypatch, fingerprint="B")                          # the page changed
    update(config, opp_cfg, tracker, "2026-10-30")
    assert [o.title for o in tracker.announce("2026-10-30", [])] == ["OIST Research Internship (Japan)"]


def test_from_news(config, opp_cfg):
    item = Item(id="n", title="QuTech opens five PhD positions in quantum error correction", link="https://n.example",
                kind="news", topic="quantum", published=NOW, text="Applications close 30 November 2026.",
                sources=["Quantum News"])
    paper = Item(id="p", title="PhD positions are scarce", link="https://p.example", kind="paper", topic="quantum",
                 published=NOW, sources=["arXiv quant-ph"])
    found = opps.from_news([item, paper], config, opp_cfg, TODAY)
    assert len(found) == 1 and found[0].type == "phd" and found[0].deadline == "2026-11-30"


def test_enrich(config, opp_cfg):
    from rssfeed.summarize import NoProviderAvailable
    o = opps.build("Quantum Intern", "https://x/1", "QECorp", "A long posting text.", TODAY, config, opp_cfg)

    class FakeProviders:
        def __init__(self, replies):
            self.replies = list(replies)

        def chat_json(self, system, user, timeout=60):
            assert user["items"][0]["title"] == "Quantum Intern"
            r = self.replies.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

    good = {"items": [{"id": "0", "summary": "A paid summer internship.", "deadline": "2027-01-10",
                       "country": "Canada", "paid": True, "eligibility": "Master's students"}]}
    assert opps.enrich([o], FakeProviders([good]), TODAY) == 1
    assert (o.summary, o.deadline, o.country, o.paid, o.eligibility, o.ai) == (
        "A paid summer internship.", "2027-01-10", "Canada", True, "Master's students", True)

    # A bad reply skips that batch; no provider left stops altogether.
    many = [opps.build(f"Quantum Intern {n}", f"https://x/{n}", "QECorp", "Text.", TODAY, config, opp_cfg)
            for n in range(15)]
    for m in many:
        m.title = "Quantum Intern"
    assert opps.enrich(many, FakeProviders([ValueError("bad"), NoProviderAvailable("out")]), TODAY) == 0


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
    assert len(state["items"]) == 4 and state["boards"] == {"QECorp": "greenhouse:qecorp", "DownCorp": f"none:{TODAY}"}

    index = (out / "index.html").read_text()
    assert 'id="opportunities"' in index and "+ 1 more on the tracker" in index
    tracker = (out / "opportunities.html").read_text()
    assert tracker.count('class="card opp"') == 4 and "{{" not in tracker
    assert 'href="opportunities.html">Opportunities' in tracker and 'href="for-me.html">For me' in tracker
    mine = (out / "for-me.html").read_text()
    assert "Road to a January 2028 PhD" in mine and "April 2027 – October 2027" in mine
    # All four fit: QEC research job, ETH QEC PhD, quantum internship, OIST watchlist entry.
    assert mine.count('class="card opp"') == 4
    for heading in ("PhD positions (1)", "Research internships (1)", "QEC roles (1)", "Programs, scholarships &amp; events (1)"):
        assert heading in mine
    assert "For you · QEC PhD" in mine and "{{" not in mine
    assert len(ET.parse(out / "for-me.xml").getroot().findall("./channel/item")) == 4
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


def make(title, type_="job", qec=False, country="", program=False):
    return opps.Opportunity(id=title, title=title, link="https://x/" + title, source="S", type=type_,
                            first_seen=TODAY, last_seen=TODAY, qec=qec, country=country, program=program)


def test_for_me():
    targets = ["Netherlands", "Switzerland"]
    assert opps.for_me(make("PhD on cat-qubit codes", "phd", qec=True, country="France"), targets) == "QEC PhD"
    assert opps.for_me(make("PhD Position on Quantum Control", "phd", country="Netherlands"), targets) == "PhD in Netherlands"
    assert opps.for_me(make("PhD Position on Dipolar Quantum Gases", "phd", country="Netherlands"), targets) == ""
    assert opps.for_me(make("PhD Position on Quantum Control", "phd", country="Poland"), targets) == ""
    assert opps.for_me(make("Quantum Compilation Intern", "internship"), targets) == "Research internship"
    assert opps.for_me(make("Mechanical Engineering Intern", "internship"), targets) == ""
    assert opps.for_me(make("Senior QEC Researcher", qec=True), targets) == "QEC role"
    assert opps.for_me(make("Quantum Sensing Scientist"), targets) == ""
    assert opps.for_me(make("Postdoc in QEC", "academic", qec=True), targets) == ""
    assert opps.for_me(make("OIST internship", "internship", program=True), targets) == "On your watchlist"


def test_company_noise_filtered(monkeypatch, config, opp_cfg):
    boilerplate = "We build error-corrected cat qubits for fault-tolerant quantum computing with our software."
    jobs = [
        {"title": "Office Manager", "link": "https://j/1", "location": "Paris", "text": boilerplate},
        {"title": "Export Control Intern", "link": "https://j/2", "location": "Paris", "text": boilerplate},
        {"title": "Quantum Compilation Intern", "link": "https://j/3", "location": "Paris", "text": boilerplate},
        {"title": "Senior Research Scientist, Quantum Error Correction", "link": "https://j/4",
         "location": "Berlin", "text": "Our software team..."},
        {"title": "Senior QEC Researcher", "link": "https://j/5", "location": "Delft", "text": ""},
    ]
    patch_sources(monkeypatch, jobs=jobs)
    postings, *_ = opps.collect(config, opp_cfg, {}, TODAY)
    found = {o.title.split(" — ")[0]: o for o in postings if o.source == "QECorp"}
    assert set(found) == {"Quantum Compilation Intern", "Senior Research Scientist, Quantum Error Correction",
                          "Senior QEC Researcher"}
    assert found["Quantum Compilation Intern"].qec is False          # company boilerplate doesn't count
    assert found["Senior Research Scientist, Quantum Error Correction"].qec is True   # "software" in text doesn't veto
    assert found["Senior QEC Researcher"].qec is True
    assert found["Quantum Compilation Intern"].summary == ""            # no company boilerplate as summary


def test_board_titles_cleaned(config, opp_cfg):
    o = opps.build("October 15, 2026 PhD Positions in Theoretical Quantum Physics", "https://b/1", "Board", "",
                   TODAY, config, opp_cfg, country="Netherlands")
    assert o.title == "PhD Positions in Theoretical Quantum Physics" and o.type == "phd" and o.country == "Netherlands"


def test_news_needs_opportunity_title(config, opp_cfg):
    grant_news = Item(id="g", title="Startup wins state grant for photon source", link="https://g.example",
                      kind="news", topic="quantum", published=NOW, text="Apply the funds to scale the quantum chip.",
                      sources=["Quantum News"])
    assert opps.from_news([grant_news], config, opp_cfg, TODAY) == []


def test_prune_and_refresh(monkeypatch, config, opp_cfg):
    tracker = opps.Tracker()
    stale = {
        "Office Manager — QECorp": dict(source="QECorp"),
        "Diamond defects confirm old theory": dict(source="Quantum News"),
        "FULLPROFESSOR": dict(source="AcademicJobsOnline — quantum computing"),
        "QuTech opens PhD positions in QEC": dict(source="Quantum News"),
    }
    for title, extra in stale.items():
        o = make(title)
        o.source = extra["source"]
        tracker.items[o.id] = o
    assert tracker.prune(config, opp_cfg) == 3
    assert list(tracker.items) == ["QuTech opens PhD positions in QEC"]

    # A stored posting tagged QEC by old rules gets today's classification when re-seen.
    patch_sources(monkeypatch)
    update(config, opp_cfg, tracker, TODAY)
    key = next(k for k, o in tracker.items.items() if o.title.startswith("Quantum Hardware Intern"))
    tracker.items[key].qec, tracker.items[key].summary = True, "Old boilerplate"
    update(config, opp_cfg, tracker, TOMORROW)
    assert tracker.items[key].qec is False and tracker.items[key].summary == ""


def test_missing_board_rechecked_weekly(monkeypatch, config, opp_cfg):
    searched = []

    def fetch_company(name, slugs, known, settings, **kw):
        searched.append(name)
        raise LookupError("no job board found")

    patch_sources(monkeypatch)
    monkeypatch.setattr(opps, "fetch_company", fetch_company)
    _, boards, statuses, _ = opps.collect(config, opp_cfg, {}, TODAY)
    assert boards == {"QECorp": f"none:{TODAY}", "DownCorp": f"none:{TODAY}"} and len(searched) == 2

    searched.clear()
    _, _, statuses, _ = opps.collect(config, opp_cfg, boards, "2026-11-03")       # 6 days later: skipped
    assert searched == [] and "rechecked weekly" in next(s.error for s in statuses if s.name == "QECorp")
    opps.collect(config, opp_cfg, boards, "2026-11-04")                          # a week later: searched again
    assert sorted(searched) == ["DownCorp", "QECorp"]


def http_error(status):
    import requests
    resp = requests.Response()
    resp.status_code = status
    return requests.HTTPError(f"{status} error", response=resp)


def test_remembered_board_survives_a_bad_day(monkeypatch, config):
    answers = {}

    def fake(platform):
        def adapter(slug, settings):
            result = answers.get(f"{platform}:{slug}", http_error(404))
            if isinstance(result, Exception):
                raise result
            return result
        return adapter

    monkeypatch.setattr(jobboards, "ADAPTERS", {p: fake(p) for p in jobboards.PLATFORMS})
    job = [{"title": "QEC Scientist", "link": "https://g/1", "text": ""}]

    answers.update({"greenhouse:qecorp": http_error(503), "lever:qecorp": job})
    with pytest.raises(jobboards.BoardUnavailable):            # server error: keep the board, don't search
        jobboards.fetch_company("QECorp", ["qecorp"], "greenhouse:qecorp", config.settings)

    answers["greenhouse:qecorp"] = []                           # board lists nothing, another one has jobs
    assert jobboards.fetch_company("QECorp", ["qecorp"], "greenhouse:qecorp", config.settings)[1] == "lever:qecorp"

    del answers["lever:qecorp"]                                 # nothing anywhere: keep the empty board
    with pytest.raises(jobboards.BoardUnavailable):
        jobboards.fetch_company("QECorp", ["qecorp"], "greenhouse:qecorp", config.settings)

    answers["greenhouse:qecorp"] = http_error(404)              # board deleted: search, then give up
    with pytest.raises(LookupError):
        jobboards.fetch_company("QECorp", ["qecorp"], "greenhouse:qecorp", config.settings)


def test_board_kept_and_postings_kept_when_board_is_down(monkeypatch, config, opp_cfg):
    patch_sources(monkeypatch)
    tracker = opps.Tracker()
    update(config, opp_cfg, tracker, TODAY)
    qecorp_jobs = {k for k, o in tracker.items.items() if o.source == "QECorp"}
    assert qecorp_jobs and tracker.boards["QECorp"] == "greenhouse:qecorp"

    def down(name, slugs, known, settings, **kw):
        raise jobboards.BoardUnavailable(f"{known} temporarily unavailable (503)")

    monkeypatch.setattr(opps, "fetch_company", down)
    statuses = update(config, opp_cfg, tracker, TOMORROW)
    assert tracker.boards["QECorp"] == "greenhouse:qecorp"           # not replaced by none:<date>
    assert qecorp_jobs <= set(tracker.items)                         # its postings are kept
    assert "temporarily unavailable" in next(s.error for s in statuses if s.name == "QECorp")


def test_new_platform_adapters(monkeypatch, config):
    personio_xml = b"""<?xml version="1.0"?><workzag-jobs><position><id>42</id><name>QEC Research Intern</name>
      <office>Munich</office><jobDescriptions><jobDescription><value>&lt;p&gt;Decoders.&lt;/p&gt;</value>
      </jobDescription></jobDescriptions></position></workzag-jobs>"""

    class Resp:
        def __init__(self, data=None, content=b""):
            self.data, self.content = data, content

        def json(self):
            return self.data

    def fake_get(url, settings):
        if "smartrecruiters" in url:
            return Resp({"content": [{"id": "7", "name": "Quantum Theorist",
                                      "location": {"city": "Paris", "country": "fr", "remote": False}}]})
        if "personio" in url:
            return Resp(content=personio_xml)
        return Resp([{"name": "PhD Intern", "url": "https://x.breezy.hr/p/1", "location": {"name": "Delft", "is_remote": True}}])

    monkeypatch.setattr(jobboards, "_get", fake_get)
    s = config.settings
    assert jobboards._smartrecruiters("acme", s)[0] == {"title": "Quantum Theorist", "location": "Paris, FR",
                                                       "link": "https://jobs.smartrecruiters.com/acme/7",
                                                       "remote": False, "text": ""}
    p = jobboards._personio("acme", s)[0]
    assert (p["title"], p["link"], p["location"], p["text"]) == (
        "QEC Research Intern", "https://acme.jobs.personio.de/job/42", "Munich", "Decoders.")
    assert jobboards._breezy("acme", s)[0]["remote"] is True


TEAMTAILOR_RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:tt="https://teamtailor.com/locations"><channel><title>IQM</title>
  <item><title>Quantum Error Correction Experiment Engineer</title>
    <description>&lt;p&gt;Run &lt;b&gt;surface code&lt;/b&gt; experiments.&lt;/p&gt;</description>
    <link>https://iqm.teamtailor.com/jobs/6692198-qec</link><remoteStatus>none</remoteStatus>
    <tt:locations><tt:location><tt:city>Espoo</tt:city><tt:country>Finland</tt:country></tt:location></tt:locations>
  </item></channel></rss>"""


def test_more_platform_adapters(monkeypatch, config):
    class Resp:
        def __init__(self, data=None, content=b"", text="", url=""):
            self.data, self.content, self.text, self.url = data, content, text, url

        def json(self):
            return self.data

    calls = []

    def fake_get(url, settings, headers=None, **kw):
        calls.append((url, headers or {}))
        if "teamtailor" in url or "careers.pasqal.com" in url:
            return Resp(content=TEAMTAILOR_RSS)
        if url.endswith("/postings.json"):
            return Resp({"data": [{"title": "Quantum Error Correction Scientist", "url": "https://careers.photonic.com/en/postings/1",
                                   "description": "<p>Design QEC codes.</p>", "compensation_visible": True,
                                   "compensation": "CA$120,000 / year", "deadline_at": "2027-01-15T23:59:00Z",
                                   "location": {"name": "Vancouver, Canada (Onsite)"}, "workplace_type": "onsite"}]})
        if "hibob" in url:
            return Resp({"jobAdDetails": [{"id": "ce50", "title": "Quantum Error Correction Researcher", "site": "Toronto",
                                           "country": "Canada", "workspaceTypeId": "remote",
                                           "description": "<p>Decoders for photonic QEC.</p>"}]})
        if "api.eu.lever.co" in url:
            return Resp([{"text": "QEC Theorist", "hostedUrl": "https://jobs.eu.lever.co/quantinuum/1",
                          "categories": {"location": "Cambridge, UK"}, "descriptionPlain": "Codes."}])
        if "nordquantique" in url:
            return Resp(text='<a href="/careers/">Careers home page link</a>'
                             '<a href="/careers/quantum-characterization-physicist/">Quantum Characterization Physicist</a>')
        raise AssertionError(url)

    monkeypatch.setattr(jobboards, "_get", fake_get)
    s = config.settings
    tt = jobboards._teamtailor("iqm", s)[0]
    assert (tt["title"], tt["location"], tt["remote"], tt["text"]) == (
        "Quantum Error Correction Experiment Engineer", "Espoo, Finland", False, "Run surface code experiments.")
    assert calls[-1][0] == "https://iqm.teamtailor.com/jobs.rss"
    jobboards._teamtailor("careers.pasqal.com", s)                       # a career site on the company's domain
    assert calls[-1][0] == "https://careers.pasqal.com/jobs.rss"

    pin = jobboards._pinpoint("careers.photonic.com", s)[0]
    assert "CA$120,000" in pin["text"] and "Application deadline: 15 January 2027" in pin["text"]
    assert pin["location"] == "Vancouver, Canada (Onsite)"

    bob = jobboards._hibob("xanadu", s)[0]
    assert calls[-1] == ("https://xanadu.careers.hibob.com/api/job-ad", {"companyidentifier": "xanadu"})
    assert (bob["link"], bob["location"], bob["remote"]) == ("https://xanadu.careers.hibob.com/jobs/ce50",
                                                             "Toronto, Canada", True)
    assert jobboards._lever_eu("quantinuum", s)[0]["link"] == "https://jobs.eu.lever.co/quantinuum/1"

    page = jobboards._page("https://www.nordquantique.com/careers/|/careers/", s)
    assert [j["title"] for j in page] == ["Quantum Characterization Physicist"]     # not the page itself


def test_detect_boards_from_careers_pages():
    d = jobboards.detect_boards
    assert d('<script src="https://boards.eu.greenhouse.io/embed/job_board/js?for=riverlane"></script>') == [
        "greenhouse:riverlane"]
    assert d('fetch("https://boards-api.greenhouse.io/v1/boards/queracomputinginc/jobs?content=true")') == [
        "greenhouse:queracomputinginc"]
    assert d('<a href="https://jobs.eu.lever.co/quantinuum">Jobs</a>') == ["lever-eu:quantinuum"]
    assert d('<a href="https://apply.workable.com/oxford-quantum-circuits-8/?lng=en">Vacancies</a>') == [
        "workable:oxford-quantum-circuits-8"]
    assert d('<a href="https://planqc-gmbh.jobs.personio.de/">Open roles</a>') == ["personio:planqc-gmbh"]
    assert d('<a href="https://xanadu.careers.hibob.com/">Jobs</a>') == ["hibob:xanadu"]
    assert d('<script src="https://assets-aws.teamtailor-cdn.com/a.js"></script>', "https://careers.pasqal.com/jobs") == [
        "teamtailor:careers.pasqal.com"]
    assert d("no hiring platform here") == []


def test_configured_board_and_moved_board(monkeypatch, config):
    answers = {"workable:phasecraft": [], "greenhouse:oldname": http_error(404),
               "lever:newname": [{"title": "QEC Intern", "link": "https://l/1", "text": ""}]}

    def fake(platform):
        def adapter(slug, settings):
            result = answers.get(f"{platform}:{slug}", http_error(404))
            if isinstance(result, Exception):
                raise result
            return result
        return adapter

    monkeypatch.setattr(jobboards, "ADAPTERS", {p: fake(p) for p in jobboards.PLATFORMS})
    # A configured board that lists nothing is a valid answer: the company isn't hiring.
    assert jobboards.fetch_company("Phasecraft", [], None, config.settings, configured="workable:phasecraft") == (
        [], "workable:phasecraft")

    # The configured board is gone: the careers page shows where the jobs are now.
    class Page:
        text, url = '<a href="https://jobs.lever.co/newname">Jobs</a>', "https://acme.example/careers"

    monkeypatch.setattr(jobboards, "_get", lambda url, settings, **kw: Page())
    jobs, board = jobboards.fetch_company("Acme", [], "greenhouse:oldname", config.settings,
                                          configured="greenhouse:oldname", careers="https://acme.example/careers")
    assert board == "lever:newname" and len(jobs) == 1
