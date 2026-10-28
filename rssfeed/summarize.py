"""Plain-language summaries via GitHub Models, with the original abstract as fallback.

GitHub Models is free inside GitHub Actions: the workflow's GITHUB_TOKEN works
as the API key when the job has `permissions: models: read`. Any failure (no
token, rate limit, bad response) just leaves an item without a summary, and the
page shows its original excerpt instead, so the edition always gets published.
"""

from __future__ import annotations

import json
import logging
import os

import requests

from .config import SummarySettings
from .models import Item

log = logging.getLogger(__name__)

ENDPOINT = "https://models.github.ai/inference/chat/completions"

SYSTEM_PROMPT = """\
You write a daily briefing on quantum computing and AI for a curious, technically \
literate reader who is not a specialist in every field.

For each item you get its id, title, type (paper, news or blog) and original text. Return JSON:
{"items": [{"id": "<id>", "summary": "...", "why": "..."}]}

- summary: 2-3 short sentences in plain English saying what was done or announced and \
what the result was. Avoid jargon; if a technical term is unavoidable, explain it in a few words.
- why: one sentence on why it matters or what it could lead to.
- Use only facts in the given text. If the text is thin, describe what the item is about \
from its title without inventing results.
- Return every id you were given, exactly once."""


class SummaryCache:
    """Summaries keyed by item id, so a same-day re-run doesn't pay for them twice."""

    def __init__(self, data: dict | None = None):
        self.data: dict[str, dict] = data or {}

    def apply(self, item: Item) -> bool:
        cached = self.data.get(item.id)
        if cached:
            item.summary, item.why = cached["summary"], cached.get("why", "")
        return bool(cached)

    def store(self, item: Item, date: str) -> None:
        self.data[item.id] = {"summary": item.summary, "why": item.why, "date": date}

    def prune(self, keep_ids: set[str]) -> None:
        self.data = {k: v for k, v in self.data.items() if k in keep_ids}


def chat_json(system: str, user: dict, settings: SummarySettings, token: str, timeout: int = 60) -> dict:
    """One GitHub Models chat call that must answer with a JSON object."""
    resp = requests.post(
        ENDPOINT,
        timeout=timeout,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
        json={
            "model": settings.model,
            "temperature": 0.3,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
        },
    )
    resp.raise_for_status()
    try:
        content = resp.json()["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"unexpected response ({exc}): {resp.text[:300]!r}") from None
    try:
        return parse_json_object(content)
    except ValueError as exc:
        raise ValueError(f"model reply isn't JSON ({exc}): {content[:300]!r}") from None


def _request(batch: list[Item], settings: SummarySettings, token: str, timeout: int) -> dict[str, dict]:
    payload_items = [
        {"id": str(n), "title": i.title, "type": i.kind, "text": i.text or i.excerpt}
        for n, i in enumerate(batch)
    ]
    results = chat_json(SYSTEM_PROMPT, {"items": payload_items}, settings, token, timeout).get("items", [])
    return {str(r["id"]): r for r in results if isinstance(r, dict) and r.get("summary")}


def parse_json_object(text: str) -> dict:
    """Parse the model's JSON reply, tolerating markdown fences or text around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object found")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("reply is not a JSON object")
    return data


def summarize(
    items: list[Item],
    settings: SummarySettings,
    cache: SummaryCache,
    date: str,
    token: str | None = None,
    timeout: int = 60,
) -> int:
    """Fill in item.summary / item.why where possible. Returns how many got summaries."""
    pending = [i for i in items if not cache.apply(i)]
    done = len(items) - len(pending)
    token = token if token is not None else os.environ.get("GITHUB_TOKEN", "")
    if not pending:
        return done
    if not settings.enabled:
        return done
    if not token:
        log.warning("summaries: no GITHUB_TOKEN, using original excerpts for %d items", len(pending))
        return done

    requests_made = 0
    for start in range(0, len(pending), settings.batch_size):
        if requests_made >= settings.max_requests:
            log.warning("summaries: request cap reached, %d items keep excerpts", len(pending) - start)
            break
        batch = pending[start : start + settings.batch_size]
        requests_made += 1
        try:
            results = _request(batch, settings, token, timeout)
        except requests.HTTPError as exc:
            log.warning("summaries: request failed (%s)", exc)
            if exc.response is not None and exc.response.status_code in (401, 403, 429):
                break  # no access or rate-limited: further requests won't succeed either
            continue
        except Exception as exc:
            log.warning("summaries: request failed (%s)", exc)
            continue
        for n, item in enumerate(batch):
            result = results.get(str(n))
            if result:
                item.summary = str(result["summary"]).strip()
                item.why = str(result.get("why", "")).strip()
                cache.store(item, date)
                done += 1
    log.info("summaries: %d/%d items summarised (%d requests)", done, len(items), requests_made)
    return done
