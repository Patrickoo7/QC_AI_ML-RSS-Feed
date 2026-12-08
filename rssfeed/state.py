"""Persistent state committed back to the repo by the daily workflow.

state/seen.json        item id -> date it was first shown (so nothing repeats)
state/summaries.json   cached summaries (so a same-day re-run is free)
state/opportunities.json  the QEC opportunities tracker
editions/DATE.json     the permanent record of each day's edition
digests/ID.json        weekly digests (and catch-up digests for a date range)
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from .curate import Edition
from .digest import Digest


class Store:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.state_dir = self.root / "state"
        self.editions_dir = self.root / "editions"
        self.digests_dir = self.root / "digests"

    # --- helpers ---
    def _read(self, path: Path, default):
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default

    def _write(self, path: Path, data) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    # --- seen items ---
    def load_seen(self) -> dict[str, str]:
        return self._read(self.state_dir / "seen.json", {})

    def save_seen(self, seen: dict[str, str], today: str, retention_days: int) -> None:
        cutoff = (date.fromisoformat(today) - timedelta(days=retention_days)).isoformat()
        self._write(self.state_dir / "seen.json", {k: v for k, v in seen.items() if v >= cutoff})

    # --- summary cache ---
    def load_summaries(self) -> dict:
        return self._read(self.state_dir / "summaries.json", {})

    def save_summaries(self, data: dict) -> None:
        self._write(self.state_dir / "summaries.json", data)

    # --- opportunities tracker ---
    def load_opportunities(self) -> dict:
        return self._read(self.state_dir / "opportunities.json", {})

    def save_opportunities(self, data: dict) -> None:
        self._write(self.state_dir / "opportunities.json", data)

    # --- editions ---
    def edition_path(self, day: str) -> Path:
        return self.editions_dir / f"{day}.json"

    def has_edition(self, day: str) -> bool:
        return self.edition_path(day).exists()

    def save_edition(self, edition: Edition) -> None:
        self._write(self.edition_path(edition.date), edition.to_dict())

    def load_editions(self) -> list[Edition]:
        """All editions, newest first."""
        paths = sorted(self.editions_dir.glob("*.json"), reverse=True)
        return [Edition.from_dict(json.loads(p.read_text(encoding="utf-8"))) for p in paths]

    # --- digests ---
    def save_digest(self, digest: Digest) -> None:
        self._write(self.digests_dir / f"{digest.id}.json", digest.to_dict())

    def load_digests(self) -> list[Digest]:
        """All digests, newest first (by the last day they cover)."""
        digests = [Digest.from_dict(json.loads(p.read_text(encoding="utf-8")))
                   for p in self.digests_dir.glob("*.json")]
        return sorted(digests, key=lambda d: (d.end, d.id), reverse=True)
