import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import pytest

from rssfeed import __main__ as cli
from rssfeed.config import load_config
from rssfeed.fetch import FetchResult, parse_feed
from rssfeed.models import Item
from rssfeed.process import build_items, normalize_link
from rssfeed.render import write_outputs

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)
FIXTURE_FOR = {
    "arXiv quant-ph": "arxiv_quant_ph.xml",
    "arXiv cs.LG": "arxiv_cs_lg.xml",
    "Magazine": "magazine_atom.xml",
}


@pytest.fixture
def config():
    return load_config(FIXTURES / "feeds.yaml")


@pytest.fixture
def results(config):
    return [
        FetchResult(s, parse_feed((FIXTURES / FIXTURE_FOR[s.name]).read_bytes())) for s in config.sources
    ]


def by_title(items):
    return {i.title: i for i in items}


def test_normalize_link():
    assert normalize_link("http://arxiv.org/abs/2610.05555v2") == "https://arxiv.org/abs/2610.05555"
    assert normalize_link("https://arxiv.org/pdf/2610.05555v1") == "https://arxiv.org/abs/2610.05555"
    assert (
        normalize_link("https://www.Example.org/post/?utm_source=rss&id=3#top")
        == "https://example.org/post?id=3"
    )


def test_build_items(config, results):
    items = by_title(build_items(results, config, now=NOW))

    assert "An old paper, revised" not in items  # arXiv replacement skipped
    assert "The Strange Life of Octopuses" not in items  # auto source, no keyword match
    assert "A Decade-Old Article About Qubits" not in items  # older than max_age_days

    surface = items["Below-threshold surface code memory on a superconducting processor"]
    assert surface.categories == {"quantum"}
    assert surface.summary.startswith("We demonstrate a logical qubit")  # arXiv prefix stripped

    # Cross-listed paper appears once, tagged with both categories and sources.
    qml = items["Quantum machine learning with variational circuits"]
    assert qml.categories == {"quantum", "ml"}
    assert qml.sources == ["arXiv quant-ph", "arXiv cs.LG"]

    assert items["Scaling laws for sparse mixture-of-experts"].summary == (
        "We fit scaling laws for sparse models & dense baselines."
    )
    assert items["New Large Language Models Learn to Prove Theorems"].categories == {"ai"}


def test_items_sorted_newest_first(config, results):
    items = build_items(results, config, now=NOW)
    dates = [i.published for i in items]
    assert dates == sorted(dates, reverse=True)


def test_previous_items_carried_forward(config, results):
    old = Item(
        id="https://example.org/earlier",
        title="Earlier quantum news",
        link="https://example.org/earlier",
        summary="",
        published=datetime(2026, 10, 20, tzinfo=timezone.utc),
        sources=["Somewhere"],
        categories={"quantum", "removed-category"},
    )
    expired = Item.from_dict({**old.to_dict(), "id": "x", "title": "Expired", "published": "2026-01-01T00:00:00+00:00"})
    items = by_title(build_items(results, config, now=NOW, previous=[old, expired]))
    assert items["Earlier quantum news"].categories == {"quantum"}
    assert "Expired" not in items


def test_write_outputs(config, results, tmp_path):
    items = build_items(results, config, now=NOW)
    results.append(FetchResult(config.sources[0], error="boom"))
    write_outputs(items, config, results, tmp_path, NOW)

    root = ET.parse(tmp_path / "feed.xml").getroot()
    assert root.tag == "rss"
    assert len(root.findall("./channel/item")) == len(items)

    quantum = ET.parse(tmp_path / "feed-quantum.xml").getroot()
    titles = [t.text for t in quantum.findall("./channel/item/title")]
    assert "Scaling laws for sparse mixture-of-experts" not in titles
    assert "Quantum machine learning with variational circuits" in titles

    data = json.loads((tmp_path / "items.json").read_text())
    assert len(data["items"]) == len(items)
    assert ET.parse(tmp_path / "sources.opml").getroot().tag == "opml"

    page = (tmp_path / "index.html").read_text()
    assert "Below-threshold surface code memory" in page
    assert "unavailable: arXiv quant-ph" in page
    assert "{{" not in page


def test_cli_end_to_end(config, tmp_path, monkeypatch):
    def fake_fetch(sources, settings):
        return [FetchResult(s, parse_feed((FIXTURES / FIXTURE_FOR[s.name]).read_bytes())) for s in sources]

    monkeypatch.setattr(cli, "fetch_all", fake_fetch)
    out = tmp_path / "public"
    assert cli.main(["--config", str(FIXTURES / "feeds.yaml"), "--out", str(out)]) == 0
    assert (out / "index.html").exists()

    # A second run can merge the first run's items.
    assert cli.main(["--config", str(FIXTURES / "feeds.yaml"), "--out", str(out), "--previous", str(out / "items.json")]) == 0


def test_keyword_matching(config):
    ai = config.categories["ai"]
    assert ai.matches("A new AI model")
    assert ai.matches("Benchmarking LLMs")  # plural
    assert not ai.matches("Ai Weiwei opens an exhibition")  # acronyms are case-sensitive
    assert not ai.matches("They said so")  # whole words only
