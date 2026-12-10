"""The only LLM call site. Owner: Person A.

Free tiers only. Providers (each enabled only if its key and model are set):
  GEMINI_API_KEY / GEMINI_MODEL     Google Gemini; GEMINI_MODEL may be a comma-separated list, tried in order
  GROQ_API_KEY / GROQ_MODEL         Groq, OpenAI-compatible
  MISTRAL_API_KEY / MISTRAL_MODEL   Mistral, OpenAI-compatible (also needs VERIFIED["mistral"]: see below)

Order: among the accurate providers with headroom, fastest first (observed latency, moving average).
A local tracker keeps requests and tokens per rolling minute for each model and skips a model that is over its
free-tier limit instead of waiting for a 429 (Groq's own remaining-tokens header is used too). After a real 429 the
model cools down (Gemini 60 s; others: retry-after, capped). A model that failed for another reason (503, network)
is tried again in a second pass if budget is left. If every model is over its local limit, the second pass tries
them anyway (better a possible 429 than a certain 422). If every model that was called failed with 429, 503, a timeout
or a network error, a final pass tries each model the local tracker skipped (it is only an estimate), fastest first,
once. Total time never exceeds `timeout`.
Never log keys, prompts or provider error bodies (they can echo headers): status codes and exception names only.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections import deque
from dataclasses import dataclass, field

import httpx

log = logging.getLogger("nightwatch.llm")

FIRST_TRY_S = 2.5          # first-try cap for a provider that still has a fallback (compiler scales it by rule count)
MIN_FALLBACK_S = 1.5       # budget kept back for the next provider when cutting a try short
MIN_TRY_S = 0.3            # no point starting a request with less than this
COOLDOWN_429_S = {"gemini": 60.0, "groq": 10.0, "mistral": 2.0}   # used when no retry-after header
COOLDOWN_MAX_S = 60.0
EWMA = 0.3


@dataclass(frozen=True)
class Limits:
    rpm: int
    tpm: int
    min_interval_s: float = 0.0


@dataclass(frozen=True)
class Provider:
    url: str
    limits: Limits
    latency_s: float        # prior for "fastest first", replaced by observed latency


PROVIDERS = {
    "gemini": Provider("https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                       Limits(rpm=10, tpm=250_000), 2.0),
    "groq": Provider("https://api.groq.com/openai/v1/chat/completions", Limits(rpm=30, tpm=8_000), 1.2),
    "mistral": Provider("https://api.mistral.ai/v1/chat/completions", Limits(rpm=60, tpm=500_000, min_interval_s=1.0), 1.5),
}
MODEL_LATENCY_S = {"gemini-3-flash-preview": 3.5}

# Accuracy gate: a provider is used only after its output matched on the trap rules and Night 0 (live check).
VERIFIED = {"gemini": True, "groq": True, "mistral": False}

last_provider: str | None = None   # "<provider>:<model>", for logs and live tests


class LLMError(Exception):
    """Every provider failed (or none is configured / all are cooling down)."""


class _ProviderError(Exception):
    def __init__(self, provider: str, kind: str, retry_after: float | None = None):
        super().__init__(f"{provider}: {kind}")
        self.kind = kind
        self.retry_after = retry_after


# --- per-model rate tracking (rolling minute) ------------------------------------------------------

@dataclass
class _Usage:
    calls: deque = field(default_factory=deque)       # [start_time, tokens] per request in the last 60 s
    last_start: float = -1e9
    remote_tokens: int | None = None                  # provider-reported remaining tokens (Groq headers)
    remote_reset_at: float = 0.0
    cooldown_until: float = 0.0
    latency: float | None = None

    def _trim(self, now: float) -> None:
        while self.calls and self.calls[0][0] <= now - 60.0:
            self.calls.popleft()

    def headroom(self, limits: Limits, est_tokens: int, now: float) -> bool:
        self._trim(now)
        if now - self.last_start < limits.min_interval_s:
            return False
        if len(self.calls) + 1 > limits.rpm or sum(c[1] for c in self.calls) + est_tokens > limits.tpm:
            return False
        if self.remote_tokens is not None and now < self.remote_reset_at and est_tokens > self.remote_tokens:
            return False
        return True

    def start(self, now: float, est_tokens: int) -> list:
        entry = [now, est_tokens]
        self.calls.append(entry)
        self.last_start = now
        return entry


_usage: dict[tuple[str, str], _Usage] = {}
_client: tuple[asyncio.AbstractEventLoop, httpx.AsyncClient] | None = None


def _reset_state() -> None:
    """Forget rate, cooldown and latency state (tests)."""
    _usage.clear()


def _state(key: tuple[str, str]) -> _Usage:
    return _usage.setdefault(key, _Usage())


def _estimate_tokens(prompt: str) -> int:
    return len(prompt) // 3 + 400          # prompt (~3.5 chars/token, rounded up) + reply and reasoning


# --- HTTP ---------------------------------------------------------------------------------------

def _http() -> httpx.AsyncClient:
    """One pooled client per event loop (keeps TLS connections warm between compiles)."""
    global _client
    loop = asyncio.get_running_loop()
    if _client is None or _client[0] is not loop or _client[1].is_closed:
        _client = (loop, httpx.AsyncClient(limits=httpx.Limits(max_connections=20, keepalive_expiry=120)))
    return _client[1]


def _seconds(value: str | None) -> float | None:
    """'12', '45.04s', '1m2.5s', '250ms' -> seconds."""
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        pass
    total, found = 0.0, False
    for number, unit in re.findall(r"([\d.]+)(ms|h|m|s)", value):
        total += float(number) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unit]
        found = True
    return total if found else None


async def _post(provider: str, url: str, headers: dict, body: dict, timeout: float) -> tuple[dict, httpx.Headers]:
    if os.getenv("PYTEST_CURRENT_TEST") and os.getenv("NIGHTWATCH_LIVE_LLM") != "1":
        raise _ProviderError(provider, "real LLM calls are blocked under pytest (set NIGHTWATCH_LIVE_LLM=1)")
    try:
        resp = await asyncio.wait_for(_http().post(url, headers=headers, json=body, timeout=timeout), timeout)
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise _ProviderError(provider, "timeout") from None
    except httpx.HTTPError as e:
        raise _ProviderError(provider, type(e).__name__) from None
    if resp.status_code == 429:
        raise _ProviderError(provider, "429", _seconds(resp.headers.get("retry-after")))
    if resp.status_code != 200:
        raise _ProviderError(provider, f"http {resp.status_code}")
    try:
        return resp.json(), resp.headers
    except ValueError:
        raise _ProviderError(provider, "non-JSON reply") from None


async def _gemini(model: str, prompt: str, timeout: float) -> tuple[str, int | None, httpx.Headers]:
    gen: dict = {"responseMimeType": "application/json", "temperature": 0}
    gen["thinkingConfig"] = {"thinkingBudget": 0} if model.startswith("gemini-2") else {"thinkingLevel": "minimal"}
    data, headers = await _post("gemini", PROVIDERS["gemini"].url.format(model=model),
                                {"x-goog-api-key": os.getenv("GEMINI_API_KEY", "")},
                                {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": gen},
                                timeout)
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    except (KeyError, IndexError, TypeError):
        raise _ProviderError("gemini", "unexpected reply shape") from None
    return text, (data.get("usageMetadata") or {}).get("totalTokenCount"), headers


async def _openai_compatible(name: str, model: str, prompt: str, timeout: float) -> tuple[str, int | None, httpx.Headers]:
    body = {"model": model, "temperature": 0, "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"}}
    if name == "groq" and "gpt-oss" in model:
        body["reasoning_effort"] = "low"
        body["include_reasoning"] = False
    data, headers = await _post(name, PROVIDERS[name].url,
                                {"Authorization": f"Bearer {os.getenv(f'{name.upper()}_API_KEY', '')}"}, body, timeout)
    try:
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise _ProviderError(name, "unexpected reply shape") from None
    return text, (data.get("usage") or {}).get("total_tokens"), headers


async def _call(name: str, model: str, prompt: str, timeout: float) -> tuple[str, int | None, httpx.Headers]:
    if name == "gemini":
        return await _gemini(model, prompt, timeout)
    return await _openai_compatible(name, model, prompt, timeout)


# --- chain ----------------------------------------------------------------------------------------

def _chain() -> list[tuple[str, str]]:
    """Configured and verified (provider, model) pairs, in configuration order (Gemini models keep their order)."""
    out = []
    for name in ("gemini", "groq", "mistral"):
        if VERIFIED.get(name) and os.getenv(f"{name.upper()}_API_KEY"):
            out += [(name, m.strip()) for m in os.getenv(f"{name.upper()}_MODEL", "").split(",") if m.strip()]
    return out


def _latency(key: tuple[str, str], position: int) -> float:
    observed = _state(key).latency
    if observed is not None:
        return observed
    return MODEL_LATENCY_S.get(key[1], PROVIDERS[key[0]].latency_s) + 0.001 * position


def _usable(key: tuple[str, str], est: int, now: float, check_limits: bool) -> bool:
    state = _state(key)
    return state.cooldown_until <= now and (not check_limits or state.headroom(PROVIDERS[key[0]].limits, est, now))


_NOT_TRANSIENT = ("unexpected reply shape", "non-JSON reply", "real LLM calls are blocked")


def _transient(kind: str) -> bool:
    """429, 503, timeout or a network error (httpx exception name): a skipped model may still answer."""
    if kind in ("429", "timeout", "http 503"):
        return True
    return not kind.startswith("http ") and not kind.startswith(_NOT_TRANSIENT)


async def complete(prompt: str, timeout: float, try_timeout: float | None = None) -> str:
    """Send `prompt` (temperature 0, JSON only) and return the raw text reply within `timeout` seconds overall.
    Raises LLMError."""
    deadline = time.monotonic() + timeout
    est = _estimate_tokens(prompt)
    chain = _chain()
    order = sorted(chain, key=lambda k: _latency(k, chain.index(k)))
    failures: list[str] = []
    kinds: list[str] = []
    retry = set(chain)
    called_keys: set[tuple[str, str]] = set()
    skipped: set[tuple[str, str]] = set()      # skipped in the first pass for local headroom only
    check_limits = True

    async def attempt(key: tuple[str, str], budget: float, now: float, remaining: float) -> str | None:
        global last_provider
        name, model = key
        state = _state(key)
        entry = state.start(now, est)
        called_keys.add(key)
        try:
            text, tokens, headers = await _call(name, model, prompt, budget)
        except _ProviderError as e:
            failures.append(f"{name}:{model} {e.kind}")
            kinds.append(e.kind)
            log.warning("%s %s failed (%s)", name, model, e.kind)
            if e.kind == "429":
                state.cooldown_until = time.monotonic() + min(e.retry_after or COOLDOWN_429_S[name], COOLDOWN_MAX_S)
                retry.discard(key)
            elif e.kind == "timeout":
                state.latency = budget if state.latency is None else max(state.latency, budget)
                if budget >= remaining - 0.05:
                    retry.discard(key)        # it already had the whole remaining budget
            elif e.kind.startswith("real LLM calls are blocked"):
                retry.discard(key)
            return None
        elapsed = time.monotonic() - now
        state.latency = elapsed if state.latency is None else (1 - EWMA) * state.latency + EWMA * elapsed
        if tokens:
            entry[1] = int(tokens)
        remaining_hdr = headers.get("x-ratelimit-remaining-tokens")
        if remaining_hdr and remaining_hdr.isdigit():
            state.remote_tokens = int(remaining_hdr)
            state.remote_reset_at = time.monotonic() + (_seconds(headers.get("x-ratelimit-reset-tokens")) or 60.0)
        last_provider = f"{name}:{model}"
        return text

    for pass_no in range(2):
        called = False
        for idx, key in enumerate(order):
            now = time.monotonic()
            remaining = deadline - now
            if remaining < MIN_TRY_S:
                break
            if key not in retry:
                continue
            if not _usable(key, est, now, check_limits):
                if pass_no == 0 and _state(key).cooldown_until <= now:
                    skipped.add(key)
                continue
            has_fallback = any(k in retry and _usable(k, est, now, check_limits) for k in order[idx + 1:])
            budget = remaining
            if has_fallback:
                budget = min(try_timeout or FIRST_TRY_S, max(remaining - MIN_FALLBACK_S, remaining * 0.5))
            called = True
            text = await attempt(key, budget, now, remaining)
            if text is not None:
                return text
        if not retry or deadline - time.monotonic() < 1.0:
            break
        check_limits = called      # pass 2: retry transient failures; if nothing had headroom, ignore local limits

    # Final pass: every call failed transiently, so try the models the local (estimated) tracker skipped,
    # fastest first, each at most once per compile.
    final = [k for k in order if k in skipped and k not in called_keys]
    if final and all(_transient(k) for k in kinds):
        for idx, key in enumerate(final):
            now = time.monotonic()
            remaining = deadline - now
            if remaining < MIN_TRY_S:
                break
            if _state(key).cooldown_until > now:
                continue
            has_fallback = any(_state(k).cooldown_until <= now for k in final[idx + 1:])
            budget = remaining
            if has_fallback:
                budget = min(try_timeout or FIRST_TRY_S, max(remaining - MIN_FALLBACK_S, remaining * 0.5))
            text = await attempt(key, budget, now, remaining)
            if text is not None:
                return text
    raise LLMError("; ".join(failures) or "no LLM provider configured, with headroom, or out of cooldown")
