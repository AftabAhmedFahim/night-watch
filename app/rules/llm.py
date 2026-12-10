"""The only LLM call site. Owner: Person A.

Free tiers only. Gemini Flash first; on 429, timeout or any provider error, Groq (OpenAI-compatible) in the same call.
After a 429 a model is skipped while it cools down (Gemini: GEMINI_COOLDOWN_S; Groq: its retry-after, capped).
A provider that failed for another reason (503 overloaded, network) is tried again if budget is left.

Env: GEMINI_API_KEY, GEMINI_MODEL, GROQ_API_KEY, GROQ_MODEL. A *_MODEL may be a comma-separated list: each free-tier
model has its own rate limit, so extra models are extra capacity. Order: first Gemini model, Groq model(s), other Gemini models.
Optional: GEMINI_THINKING (minimal|low, default minimal), GROQ_REASONING (low|medium|high, default low).
Never log keys, prompts or provider error bodies (they can echo headers): status codes and exception names only.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

import httpx

log = logging.getLogger("nightwatch.llm")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_TIMEOUT_S = 2.5     # default first-try timeout; the compiler may pass a longer one for big rulesets
GEMINI_COOLDOWN_S = 60.0
GROQ_COOLDOWN_MAX_S = 60.0
MIN_FALLBACK_S = 1.5       # budget kept back for the next provider when cutting a Gemini try short
MIN_TRY_S = 0.3            # no point starting a request with less than this

_cooldown: dict[tuple[str, str], float] = {}
_client: tuple[asyncio.AbstractEventLoop, httpx.AsyncClient] | None = None
last_provider: str | None = None   # "gemini:<model>" | "groq:<model>", for logs and the live test


class LLMError(Exception):
    """Every provider failed (or none is configured)."""


class _ProviderError(Exception):
    def __init__(self, provider: str, kind: str, retry_after: float | None = None):
        super().__init__(f"{provider}: {kind}")
        self.kind = kind
        self.retry_after = retry_after


def _http() -> httpx.AsyncClient:
    """One pooled client per event loop (keeps TLS connections warm between compiles)."""
    global _client
    loop = asyncio.get_running_loop()
    if _client is None or _client[0] is not loop or _client[1].is_closed:
        _client = (loop, httpx.AsyncClient(limits=httpx.Limits(max_connections=20, keepalive_expiry=120)))
    return _client[1]


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return float(resp.headers.get("retry-after", ""))
    except ValueError:
        return None


async def _post(provider: str, url: str, headers: dict, body: dict, timeout: float) -> dict:
    try:
        resp = await asyncio.wait_for(_http().post(url, headers=headers, json=body, timeout=timeout), timeout)
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise _ProviderError(provider, "timeout") from None
    except httpx.HTTPError as e:
        raise _ProviderError(provider, type(e).__name__) from None
    if resp.status_code == 429:
        raise _ProviderError(provider, "429", _retry_after(resp))
    if resp.status_code != 200:
        raise _ProviderError(provider, f"http {resp.status_code}")
    try:
        return resp.json()
    except ValueError:
        raise _ProviderError(provider, "non-JSON reply") from None


async def _gemini(model: str, prompt: str, timeout: float) -> str:
    gen: dict = {"responseMimeType": "application/json", "temperature": 0}
    if model.startswith("gemini-2"):
        gen["thinkingConfig"] = {"thinkingBudget": 0}
    else:
        gen["thinkingConfig"] = {"thinkingLevel": os.getenv("GEMINI_THINKING") or "minimal"}
    data = await _post("gemini", GEMINI_URL.format(model=model),
                       {"x-goog-api-key": os.getenv("GEMINI_API_KEY", "")},
                       {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": gen}, timeout)
    try:
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))
    except (KeyError, IndexError, TypeError):
        raise _ProviderError("gemini", "unexpected reply shape") from None


async def _groq(model: str, prompt: str, timeout: float) -> str:
    body = {"model": model, "temperature": 0, "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"}}
    if "gpt-oss" in model:
        body["reasoning_effort"] = os.getenv("GROQ_REASONING") or "low"
        body["include_reasoning"] = False
    data = await _post("groq", GROQ_URL, {"Authorization": f"Bearer {os.getenv('GROQ_API_KEY', '')}"}, body, timeout)
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise _ProviderError("groq", "unexpected reply shape") from None


_CALL = {"gemini": _gemini, "groq": _groq}


def _models(name: str) -> list[tuple[str, str]]:
    if not os.getenv(f"{name.upper()}_API_KEY"):
        return []
    return [(name, m.strip()) for m in os.getenv(f"{name.upper()}_MODEL", "").split(",") if m.strip()]


def _chain() -> list[tuple[str, str]]:
    """First Gemini model, then the Groq model(s), then any extra Gemini models (slower backups with their own quota)."""
    gemini = _models("gemini")
    return gemini[:1] + _models("groq") + gemini[1:]


async def complete(prompt: str, timeout: float, gemini_timeout: float | None = None) -> str:
    """Send `prompt` (temperature 0, JSON only) and return the raw text reply, within `timeout` seconds overall.
    Tries the chain in order (Gemini models, then Groq models), skipping models cooling down after a 429; a second
    pass retries models that failed for other reasons while budget is left. Raises LLMError."""
    global last_provider
    deadline = time.monotonic() + timeout
    chain = _chain()
    failures: list[str] = []
    retry: set[tuple[str, str]] = set(chain)
    for _ in range(2):
        for idx, key in enumerate(chain):
            name, model = key
            now = time.monotonic()
            remaining = deadline - now
            if key not in retry or _cooldown.get(key, 0.0) > now:
                continue
            if remaining < MIN_TRY_S:
                break
            budget = remaining
            if name == "gemini" and any(_cooldown.get(k, 0.0) <= now for k in chain[idx + 1:]):
                budget = min(gemini_timeout or GEMINI_TIMEOUT_S, max(remaining - MIN_FALLBACK_S, remaining * 0.5))
            try:
                text = await _CALL[name](model, prompt, budget)
                last_provider = f"{name}:{model}"
                return text
            except _ProviderError as e:
                failures.append(f"{name}:{model} {e.kind}")
                log.warning("%s %s failed (%s)", name, model, e.kind)
                if e.kind == "429":
                    wait = GEMINI_COOLDOWN_S if name == "gemini" else min(e.retry_after or 10.0, GROQ_COOLDOWN_MAX_S)
                    _cooldown[key] = time.monotonic() + wait
                    retry.discard(key)
                elif e.kind == "timeout" and name == "groq":
                    retry.discard(key)          # it already had the whole remaining budget
        if not retry or deadline - time.monotonic() < 1.0:
            break
    raise LLMError("; ".join(failures) or "no LLM provider configured or all cooling down")
