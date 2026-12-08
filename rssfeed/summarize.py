"""Plain-language summaries via OpenAI-compatible chat APIs, with the original abstract as fallback.

Providers are tried in the order listed under `summaries.providers` (by default
Google's Gemini API, then OpenRouter's free models). Each provider's API key
comes from the environment variable it names, which GitHub Actions fills from a
repository secret. A brief problem (a server error, a timeout, a per-minute rate
limit) gets one more try on the same provider; after that the request moves on to
the next provider, and a provider that is out of quota or rejects its key is
skipped for the rest of the run. When every provider fails, items keep their
original excerpt, so the edition always gets published; the next run fills in
what's missing.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time

import requests

from .config import ProviderSettings, SummarySettings
from .models import Item

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You write a daily briefing on quantum computing and AI for a curious, technically \
literate reader who is not a specialist in every field.

For each item you get its id, title, type (paper, news or blog) and original text. Reply with \
only a JSON object, no other text:
{"items": [{"id": "<id>", "summary": "...", "why": "..."}]}

- summary: 2-3 short sentences in plain English saying what was done or announced and \
what the result was. Avoid jargon; if a technical term is unavoidable, explain it in a few words.
- why: one sentence on why it matters or what it could lead to.
- Use only facts in the given text. If the text is thin, describe what the item is about \
from its title without inventing results.
- Return every id you were given, exactly once."""

BRIEF_PROMPT = """\
You write one-line summaries of quantum computing papers and news (mostly on quantum \
error correction) for a technically literate reader who is not a specialist.

For each item you get its id, title, type and original text. Reply with only a JSON object, \
no other text:
{"items": [{"id": "<id>", "brief": "..."}]}

- brief: one plain-English sentence, at most 30 words, saying what the work does or finds. \
If a technical term is unavoidable, explain it in a few words.
- Use only facts in the given text; don't invent results.
- Return every id you were given, exactly once."""

# Model ids that aren't plain text-chat models.
_NOT_CHAT = re.compile(r"preview|exp|tts|image|audio|live|embed|vision|guard|learnlm|aqa|-vl", re.I)


class NoProviderAvailable(RuntimeError):
    """Every provider is missing its key or was given up on during this run."""


class Providers:
    """The configured providers, in order, with per-run state (chosen model, rate pacing, failures)."""

    def __init__(self, settings: SummarySettings):
        self.settings = settings
        self.models: dict[str, str] = {}
        self.last_call: dict[str, float] = {}
        self.dead: set[str] = set()

    def key(self, p: ProviderSettings) -> str:
        return os.environ.get(p.api_key_env, "")

    def available(self) -> list[ProviderSettings]:
        return [p for p in self.settings.providers if p.name not in self.dead and self.key(p)]

    def model(self, p: ProviderSettings, timeout: int = 30) -> str:
        """p.model, or with model: auto, the best match from the provider's model list."""
        if p.model != "auto":
            return p.model
        if p.name not in self.models:
            chosen = None
            try:
                resp = requests.get(f"{p.base_url.rstrip('/')}/models", timeout=timeout,
                                    headers={"Authorization": f"Bearer {self.key(p)}"})
                resp.raise_for_status()
                ids = [str(m.get("id", "")).removeprefix("models/") for m in resp.json().get("data", [])]
                chosen = pick_model(ids, p.prefer, p.require)
            except Exception as exc:
                log.warning("summaries: %s: couldn't list models (%s)", p.name, exc)
            self.models[p.name] = chosen or p.fallback_model
            log.info("summaries: %s: using model %s", p.name, self.models[p.name])
        return self.models[p.name]

    def chat_json(self, system: str, user: dict, timeout: int = 60) -> dict:
        """Ask each available provider in turn until one returns a JSON object."""
        errors = []
        for p in self.available():
            try:
                return self._call_with_retry(p, system, user, timeout)
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else None
                errors.append(f"{p.name}: {exc}")
                if status in (401, 403, 429):
                    self.dead.add(p.name)  # bad key or out of quota: don't keep trying it this run
            except Exception as exc:
                errors.append(f"{p.name}: {exc}")
            log.warning("summaries: %s failed (%s)", p.name, errors[-1])
        if not self.available():
            raise NoProviderAvailable("; ".join(errors) or "no provider has an API key")
        raise ValueError("; ".join(errors))

    def _call_with_retry(self, p: ProviderSettings, system: str, user: dict, timeout: int) -> dict:
        """One more try on the same provider after a server error, a timeout or a short rate limit."""
        try:
            return self._call(p, system, user, timeout)
        except (requests.HTTPError, requests.Timeout, requests.ConnectionError) as exc:
            wait = retry_wait(exc)
            if wait is None:
                raise
            log.info("summaries: %s: %s; trying again in %ds", p.name, str(exc)[:120], wait)
            time.sleep(wait)
            return self._call(p, system, user, timeout)

    def _call(self, p: ProviderSettings, system: str, user: dict, timeout: int) -> dict:
        wait = p.min_interval_seconds - (time.monotonic() - self.last_call.get(p.name, 0.0))
        if wait > 0:
            time.sleep(wait)  # free tiers allow only a few requests per minute
        model = self.model(p)
        resp = requests.post(
            f"{p.base_url.rstrip('/')}/chat/completions",
            timeout=timeout,
            allow_redirects=False,  # a redirect would turn the POST into a GET and hide the real error
            headers={"Authorization": f"Bearer {self.key(p)}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0.3,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
                ],
            },
        )
        self.last_call[p.name] = time.monotonic()
        if resp.is_redirect:
            raise ValueError(f"API redirected to {resp.headers.get('Location')!r}; check base_url")
        resp.raise_for_status()
        try:
            content = resp.json()["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ValueError(f"unexpected response ({exc}): {resp.text[:300]!r}") from None
        try:
            return parse_json_object(content)
        except ValueError as exc:
            raise ValueError(f"model reply isn't JSON ({exc}): {content[:300]!r}") from None


RETRY_WAIT = 10       # seconds before trying a provider again after a server error or timeout
MAX_RATE_WAIT = 60    # a rate limit that clears within this many seconds is waited out


def retry_wait(exc: Exception) -> float | None:
    """How long to wait before trying the same provider again, or None to move on.

    Server errors and timeouts are usually brief. A 429 is waited out only when the
    provider says it clears within a minute (a per-minute limit); otherwise it most
    likely means the day's free quota is used up.
    """
    if isinstance(exc, (requests.Timeout, requests.ConnectionError)):
        return RETRY_WAIT
    resp = getattr(exc, "response", None)
    if resp is None:
        return None
    if resp.status_code >= 500:
        return RETRY_WAIT
    if resp.status_code != 429:
        return None
    header = str((resp.headers or {}).get("Retry-After", "")).strip()
    if header.isdigit():
        return max(float(header), 1.0) if int(header) <= MAX_RATE_WAIT else None
    body = str(getattr(resp, "text", "") or "")[:4000]
    delay = re.search(r'retryDelay"?\s*:\s*"?(\d+(?:\.\d+)?)s', body)       # Gemini's hint
    if delay:
        seconds = float(delay.group(1))
        return max(seconds, 1.0) if seconds <= MAX_RATE_WAIT else None
    if re.search(r"per[-_ ]?min", body, re.I):                                # OpenRouter: free-models-per-min
        return MAX_RATE_WAIT / 2
    return None


def pick_model(ids: list[str], prefer: list[str], require: str = "") -> str | None:
    """The newest chat model whose id contains `require` and the first matching preference."""
    candidates = [i for i in ids if require in i and not _NOT_CHAT.search(i)]

    def version(model_id: str) -> tuple[int, ...]:
        return tuple(int(n) for n in re.findall(r"\d+", model_id))

    for want in prefer:
        matches = [i for i in candidates if want in i]
        if matches:
            return max(matches, key=lambda i: (version(i), -len(i)))
    return None


def parse_json_object(text: str) -> dict:
    """Parse the model's JSON reply, tolerating markdown fences or text around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object found")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("reply is not a JSON object")
    return data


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

    def apply_brief(self, item: Item) -> bool:
        brief = (self.data.get(item.id) or {}).get("brief")
        if brief:
            item.brief = brief
        return bool(brief)

    def store_brief(self, item: Item, date: str) -> None:
        self.data.setdefault(item.id, {"date": date})["brief"] = item.brief

    def prune(self, keep_ids: set[str]) -> None:
        self.data = {k: v for k, v in self.data.items() if k in keep_ids}


def _request(batch: list[Item], providers: Providers, timeout: int) -> dict[str, dict]:
    payload_items = [
        {"id": str(n), "title": i.title, "type": i.kind, "text": i.text or i.excerpt}
        for n, i in enumerate(batch)
    ]
    results = providers.chat_json(SYSTEM_PROMPT, {"items": payload_items}, timeout).get("items", [])
    return {str(r["id"]): r for r in results if isinstance(r, dict) and r.get("summary")}


def summarize(
    items: list[Item],
    settings: SummarySettings,
    cache: SummaryCache,
    date: str,
    providers: Providers | None = None,
    timeout: int = 60,
) -> int:
    """Fill in item.summary / item.why where possible. Returns how many got summaries."""
    pending = [i for i in items if not cache.apply(i)]
    done = len(items) - len(pending)
    providers = providers or Providers(settings)
    if not pending or not settings.enabled:
        return done
    if not providers.available():
        names = ", ".join(f"${p.api_key_env}" for p in settings.providers)
        log.warning("summaries: no API key set (%s), using original excerpts for %d items", names, len(pending))
        return done

    requests_made = 0
    for start in range(0, len(pending), settings.batch_size):
        if requests_made >= settings.max_requests:
            log.warning("summaries: request cap reached, %d items keep excerpts", len(pending) - start)
            break
        batch = pending[start : start + settings.batch_size]
        requests_made += 1
        try:
            results = _request(batch, providers, timeout)
        except NoProviderAvailable as exc:
            log.warning("summaries: giving up, no provider left (%s)", exc)
            break
        except Exception as exc:
            log.warning("summaries: request failed on every provider (%s)", exc)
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


_ABBREVIATIONS = {"dr", "mr", "mrs", "ms", "prof", "al", "e.g", "i.e", "vs", "fig", "eq", "no", "approx", "inc", "ltd", "st"}


def first_sentence(text: str) -> str:
    """The first sentence of a summary, used as a one-liner when an item already has one."""
    text = " ".join((text or "").split())
    for match in re.finditer(r"[.!?](?=\s+[A-Z(\"'])", text):
        word = text[: match.start()].rsplit(" ", 1)[-1].lower()
        if match.group() == "." and (word in _ABBREVIATIONS or len(word) == 1):
            continue                                   # "Dr. Smith", "et al. Their", "J. Preskill"
        return text[: match.end()]
    return text


def summarize_brief(
    items: list[Item],
    settings: SummarySettings,
    cache: SummaryCache,
    date: str,
    providers: Providers | None = None,
    max_requests: int | None = None,
    timeout: int = 60,
) -> int:
    """Fill in item.brief (one sentence) where possible. Returns how many have one."""
    pending = []
    for item in items:
        if item.brief or cache.apply_brief(item):
            continue
        if item.summary:                      # already summarised in full (e.g. an earlier pick)
            item.brief = first_sentence(item.summary)
            continue
        pending.append(item)
    done = len(items) - len(pending)
    providers = providers or Providers(settings)
    if not pending or not settings.enabled or not providers.available():
        return done

    cap = settings.brief_max_requests if max_requests is None else max_requests
    size = max(settings.brief_batch_size, 1)
    requests_made = 0
    for start in range(0, len(pending), size):
        if requests_made >= cap:
            log.warning("summaries: one-liner request cap reached, %d items keep excerpts", len(pending) - start)
            break
        batch = pending[start : start + size]
        requests_made += 1
        payload = [{"id": str(n), "title": i.title, "type": i.kind, "text": i.text or i.excerpt}
                   for n, i in enumerate(batch)]
        try:
            results = providers.chat_json(BRIEF_PROMPT, {"items": payload}, timeout).get("items", [])
        except NoProviderAvailable as exc:
            log.warning("summaries: giving up on one-liners, no provider left (%s)", exc)
            break
        except Exception as exc:
            log.warning("summaries: one-liner request failed on every provider (%s)", exc)
            continue
        by_id = {str(r.get("id")): r for r in results if isinstance(r, dict) and r.get("brief")}
        for n, item in enumerate(batch):
            result = by_id.get(str(n))
            if result:
                item.brief = str(result["brief"]).strip()
                cache.store_brief(item, date)
                done += 1
    log.info("summaries: %d/%d one-liners (%d requests)", done, len(items), requests_made)
    return done
