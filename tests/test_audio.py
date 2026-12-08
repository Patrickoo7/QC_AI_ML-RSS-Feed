"""The daily audio briefing, without the voice model: Kokoro and the MP3 encoder are faked."""
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import pytest

from rssfeed import audio
from rssfeed.config import load_config
from rssfeed.curate import Edition
from rssfeed.models import Item
from rssfeed.render import pretty_date

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 8, 0, 30, tzinfo=timezone.utc)


@pytest.fixture
def config():
    c = load_config(FIXTURES / "feeds.yaml")
    c.audio.enabled = True
    c.section("qec").show_all = True
    return c


def item(n, section, **kw):
    return Item(id=f"https://x.example/{n}", title=f"Story {n}", link=f"https://x.example/{n}", kind="paper",
                topic="quantum", published=NOW, section=section, **kw)


def edition():
    e = Edition(date="2026-12-08", generated=NOW)
    e.top = [item(1, "qec", summary="A $T$ gate trick, e.g. for QEC.", why="Cheaper magic states.")]
    e.sections = {"qec": [item(2, "qec", summary="Second.")], "ai": [item(3, "ai", summary="An LLM result.")]}
    e.more = {"qec": [item(4, "qec", brief="A new LDPC decoder."), item(5, "qec")],    # 5 has no one-liner
              "ai": [item(6, "ai")]}
    e.opportunities = [{"title": "QEC PhD — QuTech"}, {"title": "Quantum intern — IQM"}]
    return e


def test_speakable():
    assert audio.speakable("A $\\mathcal{O}(d^2)$ QEC & LDPC result, e.g. at https://arxiv.org/abs/1") == (
        "A O(d to the 2) Q E C and L D P C result, for example at")
    assert audio.speakable("qLDPC codes beat AI-written ones") == "q L D P C codes beat AI-written ones"


def test_script_follows_the_page(config):
    segments = audio.script(edition(), config, pretty_date)
    titles = [s.title for s in segments]
    assert titles == ["Introduction", "Story 1", "Story 2", "Story 4", "Story 3", "QEC opportunities", "The end"]
    assert segments[0].text.startswith("Your quantum computing and A I briefing for Tuesday, 8 December 2026.")
    assert "First, the top stories. Story 1. A T gate trick, for example for Q E C." in segments[1].text
    assert "Why it matters: Cheaper magic states." in segments[1].text
    assert segments[3].text.startswith("Also in Quantum error correction today. Story 4. A new L D P C decoder.")
    assert segments[1].url == "https://x.example/1" and segments[5].url == ""
    assert "There are 2 new Q E C opportunities today, including Q E C PhD; Quantum intern" in segments[5].text


def fake_voice(monkeypatch, calls):
    """Two seconds of silence per segment; no numpy, Kokoro or LAME needed (they're only in requirements-audio.txt)."""
    def synthesize(segments, config, models):
        calls.append(len(segments))
        rate = 24000
        chapters, t = [], 0.0
        for s in segments:
            chapters.append({"title": s.title, "start": t, **({"url": s.url} if s.url else {})})
            t += 2.0
        return [0.0] * int(rate * t), rate, chapters

    monkeypatch.setattr(audio, "synthesize", synthesize)
    monkeypatch.setattr(audio, "encode_mp3", lambda samples, rate, kbps: b"ID3" + b"\0" * 1000)


def test_episode_and_podcast_feed(config, tmp_path, monkeypatch):
    calls = []
    fake_voice(monkeypatch, calls)
    out = tmp_path / "audio"
    ed = edition()
    assert audio.make_episode(config, ed, out, tmp_path, False, pretty_date) is True
    meta = json.loads((out / "2026-12-08.json").read_text())
    assert meta["duration"] == 14.0 and meta["chapters"][1] == {"title": "Story 1", "start": 2.0, "url": "https://x.example/1"}
    assert audio.make_episode(config, ed, out, tmp_path, False, pretty_date) is False    # already up to date
    ed.generated = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)                     # edition rebuilt
    assert audio.make_episode(config, ed, out, tmp_path, False, pretty_date) is True and calls == [7, 7]

    for day in ["2026-11-20", "2026-11-21"]:                                              # older episodes
        (out / f"{day}.mp3").write_bytes(b"x")
        (out / f"{day}.json").write_text(json.dumps({"generated": NOW.isoformat(), "duration": 60, "chapters": []}))
    audio.prune(out, keep=2)
    assert sorted(p.name for p in out.iterdir()) == ["2026-11-21.json", "2026-11-21.mp3", "2026-12-08.json", "2026-12-08.mp3"]

    feed = ET.fromstring(audio.build_podcast(config, audio.episodes(out, 7), NOW, pretty_date))
    items = feed.findall("./channel/item")
    assert [i.findtext("title") for i in items] == ["Briefing — Tuesday, 8 December 2026", "Briefing — Saturday, 21 November 2026"]
    enclosure = items[0].find("enclosure").attrib
    assert enclosure == {"url": "https://example.github.io/briefing/audio/2026-12-08.mp3", "length": "1003",
                         "type": "audio/mpeg"}
    itunes = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
    assert items[0].findtext(f"{itunes}duration") == "14"
    assert feed.find(f"./channel/{itunes}image").attrib["href"] == "https://example.github.io/briefing/static/cover.png"
    assert "<li>Story 1</li>" in items[0].findtext("description")


def test_feed_only_cli(config, tmp_path, monkeypatch):
    cfg = tmp_path / "feeds.yaml"
    cfg.write_text((FIXTURES / "feeds.yaml").read_text() + "\naudio:\n  enabled: true\n")
    assert audio.main(["--config", str(cfg), "--out", str(tmp_path / "public"), "--feed-only"]) == 0
    feed = ET.parse(tmp_path / "public" / "podcast.xml").getroot()
    assert feed.findall("./channel/item") == [] and feed.findtext("./channel/title") == "Test Briefing (audio)"
