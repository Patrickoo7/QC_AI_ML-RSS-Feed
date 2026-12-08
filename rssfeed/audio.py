"""The daily audio briefing: today's edition read aloud as one MP3, plus a podcast feed.

Made on GitHub right after the text edition is published (the "audio" job in
.github/workflows/daily.yml):

    python -m rssfeed.audio --out public --models DIR   # today's MP3 + chapters, podcast.xml
    python -m rssfeed.audio --out public --feed-only    # only (re)write podcast.xml

The voice is Kokoro (Apache-2.0), the same open model as the page's "HD voice", run
with kokoro-onnx on the runner's CPU (requirements-audio.txt). Only titles and the
briefing's own summaries are read, never article text.

public/audio/DATE.mp3    the episode
public/audio/DATE.json   its chapters (start time of each story) and details for the feed
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime
from html import escape
from pathlib import Path

from .config import Config, load_config
from .curate import Edition
from .models import Item
from .state import Store

log = logging.getLogger("rssfeed.audio")

ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"
ET.register_namespace("itunes", ITUNES_NS)

# Read letter by letter (Kokoro would otherwise try to pronounce them as words).
SPELLED = ["QEC", "QKD", "LDPC", "qLDPC", "GKP", "NISQ", "QPU", "GPU", "CPU", "LLM", "LLMs", "HPC", "AI", "ML",
           "RL", "EU", "UK", "US"]
SAY = {"e.g.": "for example", "i.e.": "that is", "et al.": "and colleagues", "vs.": "versus", "&": "and",
       "~": "about ", "≈": "about ", "→": "to", "×": " times "}


@dataclass
class Segment:
    title: str            # chapter title (player bar, podcast chapters)
    text: str             # what is read
    url: str = ""         # the story it belongs to (to highlight its card)


def _spell(word: str) -> str:
    letters = [c for c in word if c.isalnum()]
    return " ".join(letters if word != "qLDPC" else ["q"] + list("LDPC"))


def speakable(text: str) -> str:
    """Text as it should be read aloud: no LaTeX, links or markup; acronyms spelled out."""
    t = re.sub(r"https?://\S+", "", text or "")
    t = re.sub(r"\\(?:mathcal|mathrm|mathbf|text|operatorname)\{([^}]*)\}", r"\1", t)
    t = re.sub(r"\\([A-Za-z]+)", r"\1", t)                        # \alpha -> alpha
    t = t.replace("$", "").replace("{", "").replace("}", "").replace("_", " ").replace("^", " to the ")
    t = re.sub(r"[*`#]+", "", t)
    for phrase, said in SAY.items():
        t = t.replace(phrase, f" {said} ")
    for word in sorted(SPELLED, key=len, reverse=True):
        t = re.sub(rf"(?<![\w-]){re.escape(word)}(?![\w-])", _spell(word), t)
    return re.sub(r"\s+", " ", t).strip()


def _story(item: Item, lead: str = "") -> Segment:
    body = item.summary or item.excerpt
    text = f"{lead} {item.title}. {body}"
    if item.why:
        text += f" Why it matters: {item.why}"
    return Segment(item.title, speakable(text), item.link)


def script(edition: Edition, config: Config, pretty_date) -> list[Segment]:
    """The episode, in the same order as the page: top picks, sections, more QEC, opportunities."""
    picks = edition.picked()
    segments = [Segment("Introduction", speakable(
        f"Your quantum computing and AI briefing for {pretty_date(edition.date)}. "
        f"{len(picks)} stories today." if picks else
        f"Your quantum computing and AI briefing for {pretty_date(edition.date)}. Nothing new today."))]
    for n, item in enumerate(edition.top):
        segments.append(_story(item, "First, the top stories." if n == 0 else ""))
    for section in config.sections:
        items = edition.sections.get(section.id) or []
        for n, item in enumerate(items):
            segments.append(_story(item, f"Next, {section.title}." if n == 0 else ""))
        listed = edition.more.get(section.id, []) if section.show_all else []
        listed = [i for i in listed if i.brief]
        for n, item in enumerate(listed):
            lead = f"Also in {section.title} today." if n == 0 else ""
            segments.append(Segment(item.title, speakable(f"{lead} {item.title}. {item.brief}"), item.link))
    opps = edition.opportunities
    if opps:
        names = "; ".join(o.get("title", "").split(" — ")[0] for o in opps[:3])
        segments.append(Segment("QEC opportunities", speakable(
            f"{'There is one new QEC opportunity' if len(opps) == 1 else f'There are {len(opps)} new QEC opportunities'}"
            f" today, including {names}. Open the For me page for details.")))
    if edition.digest:
        segments.append(Segment("QEC weekly", speakable(
            "This week's QEC digest is out too, with every QEC paper of the week. You'll find it on the site.")))
    segments.append(Segment("The end", "That's the briefing for today."))
    return segments


def synthesize(segments: list[Segment], config: Config, models: Path):
    """Read every segment with Kokoro. Returns (samples, sample_rate, chapters)."""
    import numpy as np
    from kokoro_onnx import Kokoro

    a = config.audio
    kokoro = Kokoro(str(models / a.model), str(models / a.voices))
    parts, chapters, total, rate = [], [], 0, 24000
    for seg in segments:
        samples, rate = kokoro.create(seg.text, voice=a.voice, speed=a.speed, lang="en-us")
        pause = np.zeros(int(rate * a.pause_seconds), dtype=np.float32)
        chapters.append({"title": seg.title, "start": round(total / rate, 2), **({"url": seg.url} if seg.url else {})})
        parts += [samples.astype(np.float32), pause]
        total += len(samples) + len(pause)
        log.info("audio: %5.1fs  %s", len(samples) / rate, seg.title[:70])
    return np.concatenate(parts), rate, chapters


def encode_mp3(samples, rate: int, kbps: int) -> bytes:
    import lameenc
    import numpy as np

    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    encoder = lameenc.Encoder()
    encoder.set_bit_rate(kbps)
    encoder.set_in_sample_rate(rate)
    encoder.set_channels(1)
    encoder.set_quality(2)
    return bytes(encoder.encode(pcm) + encoder.flush())


def episodes(audio_dir: Path, keep: int) -> list[dict]:
    """The newest `keep` episodes in audio_dir (each has DATE.mp3 and DATE.json), newest first."""
    found = []
    for meta_path in sorted(audio_dir.glob("*.json"), reverse=True):
        mp3 = meta_path.with_suffix(".mp3")
        if not mp3.exists() or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", meta_path.stem):
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        found.append({**meta, "date": meta_path.stem, "bytes": mp3.stat().st_size})
        if len(found) >= keep:
            break
    return found


def prune(audio_dir: Path, keep: int) -> None:
    """Keep only the newest `keep` episodes on the site (older ones stay in the GitHub release)."""
    kept = {e["date"] for e in episodes(audio_dir, keep)}
    for path in audio_dir.glob("*"):
        if path.suffix in (".mp3", ".json") and path.stem not in kept:
            path.unlink()


def build_podcast(config: Config, eps: list[dict], now: datetime, pretty_date) -> bytes:
    s, a = config.settings, config.audio
    site = s.site_url
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = a.podcast_title or f"{s.title} (audio)"
    ET.SubElement(channel, "link").text = site
    ET.SubElement(channel, "description").text = (
        f"{s.description} Read aloud every morning by Kokoro, an open-source neural voice.").strip()
    ET.SubElement(channel, "language").text = "en"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(now)
    ET.SubElement(channel, f"{{{ITUNES_NS}}}author").text = s.title
    ET.SubElement(channel, f"{{{ITUNES_NS}}}image", href=f"{site}static/cover.png")
    ET.SubElement(channel, f"{{{ITUNES_NS}}}category", text="Science")
    ET.SubElement(channel, f"{{{ITUNES_NS}}}explicit").text = "false"
    ET.SubElement(channel, f"{{{ITUNES_NS}}}type").text = "episodic"
    ET.SubElement(channel, f"{{{ITUNES_NS}}}block").text = "Yes"     # personal feed: keep it out of directories
    for ep in eps:
        date = ep["date"]
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = f"Briefing — {pretty_date(date)}"
        ET.SubElement(item, "link").text = f"{site}archive/{date}.html"
        ET.SubElement(item, "guid", isPermaLink="false").text = f"qcai-briefing-audio-{date}"
        ET.SubElement(item, "pubDate").text = format_datetime(datetime.fromisoformat(ep["generated"]))
        ET.SubElement(item, "enclosure", url=f"{site}audio/{date}.mp3", length=str(ep["bytes"]), type="audio/mpeg")
        ET.SubElement(item, f"{{{ITUNES_NS}}}duration").text = str(int(round(ep.get("duration", 0))))
        stories = "".join(f"<li>{escape(c['title'])}</li>" for c in ep.get("chapters", [])
                          if c.get("url"))
        ET.SubElement(item, "description").text = (
            f'<p>Today\'s picks, read aloud. <a href="{site}archive/{date}.html">Read the edition</a>.</p>'
            + (f"<ol>{stories}</ol>" if stories else ""))
    ET.indent(rss)
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


def make_episode(config: Config, edition: Edition, audio_dir: Path, models: Path, force: bool, pretty_date) -> bool:
    """Write DATE.mp3 and DATE.json for the edition. Returns False if an up-to-date one exists."""
    mp3, meta_path = audio_dir / f"{edition.date}.mp3", audio_dir / f"{edition.date}.json"
    if mp3.exists() and meta_path.exists() and not force:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("edition_generated") == edition.generated.isoformat():
            print(f"Audio for {edition.date} is already up to date.")
            return False
    segments = script(edition, config, pretty_date)
    started = datetime.now(timezone.utc)
    samples, rate, chapters = synthesize(segments, config, models)
    data = encode_mp3(samples, rate, config.audio.bitrate_kbps)
    audio_dir.mkdir(parents=True, exist_ok=True)
    mp3.write_bytes(data)
    duration = len(samples) / rate
    meta_path.write_text(json.dumps({
        "date": edition.date, "edition_generated": edition.generated.isoformat(),
        "generated": datetime.now(timezone.utc).isoformat(), "duration": round(duration, 1),
        "voice": config.audio.voice, "chapters": chapters,
    }, indent=1), encoding="utf-8")
    took = (datetime.now(timezone.utc) - started).total_seconds()
    print(f"Audio for {edition.date}: {duration / 60:.1f} min, {len(chapters)} chapters, "
          f"{len(data) / 1e6:.1f} MB, made in {took:.0f} s")
    return True


def main(argv: list[str] | None = None) -> int:
    from .render import pretty_date

    parser = argparse.ArgumentParser(description="Make the daily audio briefing (MP3) and the podcast feed.")
    parser.add_argument("--config", default="feeds.yaml")
    parser.add_argument("--root", default=".", help="where editions/ live")
    parser.add_argument("--out", default="public", help="the built site; audio goes in OUT/audio")
    parser.add_argument("--models", default="models", help="folder with the Kokoro model and voices files")
    parser.add_argument("--date", default="", help="edition date (default: the newest edition)")
    parser.add_argument("--feed-only", action="store_true", help="don't make audio, only write podcast.xml")
    parser.add_argument("--force", action="store_true", help="remake the audio even if it's up to date")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")

    config = load_config(args.config)
    if not config.audio.enabled:
        print("Audio is turned off (audio.enabled in feeds.yaml).")
        return 0
    out = Path(args.out)
    audio_dir = out / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    if not args.feed_only:
        editions = Store(args.root).load_editions()
        edition = next((e for e in editions if e.date == args.date), None) if args.date else \
            (editions[0] if editions else None)
        if not edition:
            print("No edition to read.", file=sys.stderr)
            return 1
        make_episode(config, edition, audio_dir, Path(args.models), args.force, pretty_date)

    prune(audio_dir, config.audio.keep_days)
    eps = episodes(audio_dir, config.audio.keep_days)
    (out / "podcast.xml").write_bytes(build_podcast(config, eps, datetime.now(timezone.utc), pretty_date))
    print(f"podcast.xml: {len(eps)} episodes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
